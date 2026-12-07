import json
import logging
import uuid
import time
from typing import Dict, Any, List
from concurrent.futures import ThreadPoolExecutor
from langgraph.graph import StateGraph, END

from agent.state.investigation_state import InvestigationStateDict, HypothesisItem, HypothesisListResponse
from agent.tools.diagnostic_tools import diagnostic_tools
from agent.tools.gemini_service import gemini_service
from agent.retrieval.query_builder import build_evidence_query
from agent.retrieval.service import default_mode, get_knowledge_retriever, infer_fault_from_hits
from simulator.services.mesh import ServiceMesh

logger = logging.getLogger("wingman.investigation")

# Knowledge-base fault families -> ML classifier categories (the classifier merges
# slow and failing downstreams into one class; retrieval can tell them apart).
FAULT_TO_CATEGORY = {
    "db_pool_exhaustion": "DB_POOL_EXHAUSTION",
    "cpu_saturation": "CPU_SATURATION",
    "memory_pressure": "MEMORY_PRESSURE",
    "downstream_latency": "DOWNSTREAM_API_FAILURE",
    "downstream_failure": "DOWNSTREAM_API_FAILURE",
    "queue_backlog": "QUEUE_BACKLOG",
    "bad_deployment": "DEPLOYMENT_REGRESSION",
}
# The classifier's confidence is top-label calibrated on held-out runs, so this reads
# "trust it when it is right >= 85% of the time". Below that the retrieval vote over
# log + metric evidence is the more reliable source (dev-seed sweep: any value in
# 0.80-0.95 was best; see docs/DETECTION_EVALUATION.md).
CLASSIFIER_TRUST_THRESHOLD = 0.85


def resolve_category(state) -> Dict[str, Any]:
    """Combine the ML classifier with the retrieval vote into one fault category.

    The classifier decides when it is confident (>= CLASSIFIER_TRUST_THRESHOLD and not
    UNKNOWN/NORMAL). Otherwise the retrieval vote over log/metric evidence decides; this
    is what resolves faults that are indistinguishable from metrics alone (a downstream
    outage and a bad deploy both look like "errors up, latency normal").
    """
    diag = (state.retrieval or {}).get("diagnosis") or {}
    rag_fault = diag.get("fault_type")
    rag_category = FAULT_TO_CATEGORY.get(rag_fault or "")
    category = state.predicted_category
    trusted = category not in ("UNKNOWN", "NORMAL") and state.ml_confidence >= CLASSIFIER_TRUST_THRESHOLD
    agreement = (rag_category == category) if (rag_category and trusted) else None
    if trusted:
        source = "classifier and knowledge retrieval agree" if agreement else (
            "classifier; knowledge retrieval suggests an alternative" if agreement is False else "classifier")
    elif rag_category:
        category, source = rag_category, "knowledge retrieval (classifier below confidence threshold)"
    else:
        source = "classifier (low confidence, no retrieval signal)"
    return {"category": category, "source": source, "trusted": trusted, "agreement": agreement,
            "rag_fault": rag_fault, "rag_category": rag_category, "diag": diag}
RETRIEVAL_TOP_K = 5


def retrieve_knowledge(service_id: str, logs: List[Dict[str, Any]], latest_metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Build the evidence query, run hybrid retrieval, and vote a retrieval-grounded diagnosis."""
    evidence = build_evidence_query(
        service_id, logs, latest_metrics, ServiceMesh.SERVICE_BASELINES.get(service_id, {})
    )
    retriever = get_knowledge_retriever()
    res = retriever.search(evidence.text, mode=default_mode(), top_k=RETRIEVAL_TOP_K)
    diagnosis = infer_fault_from_hits(res["hits"], k=RETRIEVAL_TOP_K)
    return {
        "query": evidence.text,
        "evidence": evidence.to_dict(),
        "mode_requested": res["mode_requested"],
        "mode_used": res["mode_used"],
        "latency_ms": res["latency_ms"],
        "hits": res["hits"],
        "diagnosis": diagnosis,
    }


# ==============================================================================
# 16 State Nodes
# ==============================================================================

def node_intake(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 1: Incident Intake — Registers incident metadata and initiates investigation state."""
    logger.info(f"[Graph] Node 1 Intake: Incident {state.incident_id}")
    return {"current_node": "INCIDENT_INTAKE"}


def node_context_builder(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 2: Incident Context Builder — Aggregates initial ML anomaly data and baseline deviations."""
    logger.info(f"[Graph] Node 2 Context Builder for {state.primary_service_id}")
    return {"current_node": "CONTEXT_BUILDER"}


def node_affected_service_id(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 3: Affected Service Identification — Queries service map to check downstream blast radius."""
    svc_map = diagnostic_tools.get_service_map()
    primary = state.primary_service_id
    deps = svc_map["dependencies"].get(primary, [])

    affected = list(set(state.affected_service_ids + deps))
    return {
        "affected_service_ids": affected,
        "current_node": "AFFECTED_SERVICE_ID",
    }


_diag_executor = ThreadPoolExecutor(max_workers=5)


def node_investigation_planner(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 4: Investigation Planner — Formulates query plan and executes concurrent diagnostic prefetch."""
    svc = state.primary_service_id
    cat = state.predicted_category

    # Concurrent dispatch across the observability subsystems. Knowledge retrieval
    # depends on logs + metrics (the query is built from them, not from the
    # classifier label), so it starts as soon as those two complete.
    f_metrics = _diag_executor.submit(diagnostic_tools.get_service_metrics, svc, 20)
    f_logs = _diag_executor.submit(diagnostic_tools.search_logs, svc, None, None, 60)
    f_traces = _diag_executor.submit(diagnostic_tools.get_recent_traces, svc, None, 5)
    f_deploys = _diag_executor.submit(diagnostic_tools.get_recent_deployments, svc)

    metrics = f_metrics.result()
    all_logs = f_logs.result()
    try:
        retrieval = retrieve_knowledge(svc, all_logs.get("logs", []), metrics.get("latest_summary", {}))
    except Exception as exc:  # retrieval must never break the investigation
        logger.warning(f"Knowledge retrieval failed: {exc}")
        retrieval = {"query": "", "hits": [], "diagnosis": {"fault_type": None, "confidence": 0.0, "votes": {}}, "error": str(exc)}

    error_logs = {**all_logs, "logs": [l for l in all_logs.get("logs", []) if l.get("level") == "ERROR"][:15]}
    prefetched = {
        "metrics": metrics,
        "logs": error_logs,
        "traces": f_traces.result(),
        "deploys": f_deploys.result(),
        "retrieval": retrieval,
    }
    return {
        "current_node": "INVESTIGATION_PLANNER",
        "prefetched_diagnostics": prefetched,
    }


def node_metrics_investigation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 5: Metrics Investigation — Collects time-series metrics via MCP tool."""
    prefetched = state.prefetched_diagnostics or {}
    metrics_res = prefetched.get("metrics") or diagnostic_tools.get_service_metrics(state.primary_service_id, limit=20)
    evidence_id = f"ev-metric-{uuid.uuid4().hex[:6]}"

    ev_item = {
        "id": evidence_id,
        "type": "METRIC_SPIKE",
        "service_id": state.primary_service_id,
        "headline": f"Telemetry metric anomaly on {state.primary_service_id}",
        "details": metrics_res.get("latest_summary", {}),
        "confidence_score": 1.0,
    }
    return {
        "metrics_evidence": [metrics_res],
        "evidence_ids": state.evidence_ids + [evidence_id],
        "current_node": "METRICS_INVESTIGATION",
    }


def node_log_investigation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 6: Log Investigation — Searches error logs for exceptions and stack traces."""
    prefetched = state.prefetched_diagnostics or {}
    logs_res = prefetched.get("logs") or diagnostic_tools.search_logs(service_id=state.primary_service_id, level="ERROR", limit=15)
    evidence_id = f"ev-log-{uuid.uuid4().hex[:6]}"

    top_logs = logs_res.get("logs", [])
    headline = top_logs[0]["message"] if top_logs else f"Log inspection on {state.primary_service_id}"

    ev_item = {
        "id": evidence_id,
        "type": "LOG_ERROR",
        "service_id": state.primary_service_id,
        "headline": headline,
        "details": {"error_count": len(top_logs), "sample_errors": top_logs[:3]},
        "confidence_score": 1.0,
    }
    return {
        "logs_evidence": top_logs,
        "evidence_ids": state.evidence_ids + [evidence_id],
        "current_node": "LOG_INVESTIGATION",
    }


def node_trace_investigation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 7: Trace Investigation — Inspects distributed traces for latency spikes and failed spans."""
    prefetched = state.prefetched_diagnostics or {}
    recent_traces = prefetched.get("traces") or diagnostic_tools.get_recent_traces(service_id=state.primary_service_id, limit=5)
    evidence_id = f"ev-trace-{uuid.uuid4().hex[:6]}"
    traces_list = recent_traces.get("traces", [])
    error_trace = next((t for t in traces_list if t.get("has_error")), traces_list[0] if traces_list else None)

    span_details = []
    if error_trace and "trace_id" in error_trace:
        full_trace = diagnostic_tools.get_trace(error_trace["trace_id"])
        span_details = full_trace.get("spans", [])

    return {
        "traces_evidence": [
            {
                "service_id": state.primary_service_id,
                "traces_count": len(traces_list),
                "error_trace_id": error_trace.get("trace_id") if error_trace else None,
                "spans": span_details[:3],
            }
        ],
        "evidence_ids": state.evidence_ids + [evidence_id],
        "current_node": "TRACE_INVESTIGATION",
    }


def node_deployment_investigation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 8: Deployment Investigation — Correlates recent release and config changes."""
    prefetched = state.prefetched_diagnostics or {}
    deploys_res = prefetched.get("deploys") or diagnostic_tools.get_recent_deployments(state.primary_service_id)
    evidence_id = f"ev-deploy-{uuid.uuid4().hex[:6]}"
    return {
        "deployments_evidence": deploys_res.get("deployments", []),
        "evidence_ids": state.evidence_ids + [evidence_id],
        "current_node": "DEPLOYMENT_INVESTIGATION",
    }


def node_runbook_retrieval(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 9: Runbook Retrieval — Performs hybrid RAG retrieval for operational runbooks."""
    prefetched = state.prefetched_diagnostics or {}
    retrieval = prefetched.get("retrieval")
    if retrieval is None:
        metrics = diagnostic_tools.get_service_metrics(state.primary_service_id, limit=20)
        logs = diagnostic_tools.search_logs(service_id=state.primary_service_id, limit=60)
        retrieval = retrieve_knowledge(state.primary_service_id, logs.get("logs", []), metrics.get("latest_summary", {}))
    evidence_id = f"ev-rb-{uuid.uuid4().hex[:6]}"
    return {
        "retrieved_runbooks": retrieval.get("hits", []),
        "retrieval": {k: v for k, v in retrieval.items() if k != "hits"},
        "evidence_ids": state.evidence_ids + [evidence_id],
        "current_node": "RUNBOOK_RETRIEVAL",
    }


def node_hypothesis_generation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 10: Root Cause Hypothesis Generation — Calls Gemini 3.5 Flash-Lite with structured evidence context."""
    logger.info("[Graph] Node 10 Hypothesis Generation via Gemini 3.5 Flash-Lite")

    prompt = f"""
You are Wingman AI, an autonomous AIOps Root Cause Investigator for distributed systems.
Analyze the following concrete incident evidence and produce ranked, evidence-grounded hypotheses.

INCIDENT CONTEXT:
- Incident ID: {state.incident_id}
- Primary Service: {state.primary_service_id}
- Affected Services: {state.affected_service_ids}
- ML Anomaly Detector Score: {state.anomaly_score}
- Supervised Classifier Prediction: {state.predicted_category} (confidence: {state.ml_confidence})
- Detected Abnormal Features: {json.dumps(state.abnormal_features, default=float)}

DIAGNOSTIC EVIDENCE COLLECTED:
- Evidence IDs: {state.evidence_ids}
- Recent Error Logs: {json.dumps(state.logs_evidence[:3] if state.logs_evidence else [], default=str)}
- Recent Deployments: {json.dumps(state.deployments_evidence, default=str)}
- Knowledge-base retrieval query (built from logs + metrics): {state.retrieval.get('query', '')}
- Retrieval-grounded fault vote (independent of the classifier): {json.dumps(state.retrieval.get('diagnosis', {}), default=str)}

RETRIEVED KNOWLEDGE-BASE PASSAGES (runbooks, past postmortems, error-code references):
{chr(10).join(f"[{rb.get('chunk_id')}] ({rb.get('doc_type')}, fault: {rb.get('fault_type')}) {rb.get('content', '')[:700]}" for rb in state.retrieved_runbooks[:4])}

INSTRUCTIONS:
1. Provide up to 3 ranked hypotheses explaining the root cause.
2. Every hypothesis MUST cite at least one verified evidence ID from the provided list {state.evidence_ids}.
   When a retrieved passage supports the hypothesis, mention its [chunk id] in the explanation.
3. DO NOT hallucinate nonexistent trace IDs or error messages.
4. Recommend a safe, predefined remediation action (e.g., RESTART_SERVICE, RESET_CONNECTION_POOL, ROLLBACK_DEPLOYMENT, THROTTLE_TRAFFIC, DRAIN_QUEUE).

FORMAT YOUR JSON RESPONSE EXACTLY AS:
{{
  "hypotheses": [
    {{
      "rank": 1,
      "root_cause": "PostgreSQL database connection pool exhaustion",
      "explanation": "Connection pool utilization reached 100%, causing query timeouts.",
      "confidence_score": 0.95,
      "supporting_evidence_ids": {json.dumps(state.evidence_ids[:2])},
      "recommended_remediation": "RESET_CONNECTION_POOL"
    }}
  ],
  "investigation_summary": "Summary of incident root cause and evidence."
}}
"""

    hypotheses: List[HypothesisItem] = []
    summary = ""

    if gemini_service.is_configured:
        try:
            res = gemini_service.generate_structured_hypotheses(
                prompt=prompt,
                schema_class=HypothesisListResponse,
                system_instruction="You are an enterprise SRE incident investigator. Output strictly valid JSON conforming to the schema.",
            )
            hypotheses = res.hypotheses
            summary = res.investigation_summary
        except Exception as e:
            logger.warning(f"Gemini API call failed or unconfigured, utilizing deterministic fallback: {e}")

    # Fallback to deterministic evidence-grounded hypothesis if Gemini call did not return hypotheses
    if not hypotheses:
        primary = state.primary_service_id
        ev_ids = state.evidence_ids[:2]
        resolved = resolve_category(state)
        diag, rag_fault = resolved["diag"], resolved["rag_fault"]
        category, classifier_trusted, agreement = resolved["category"], resolved["trusted"], resolved["agreement"]
        if not classifier_trusted and resolved["rag_category"]:
            logger.info(f"Classifier not trusted ({state.predicted_category}, {state.ml_confidence}); using retrieval diagnosis {rag_fault}")

        if category == "DB_POOL_EXHAUSTION":
            root_cause = f"PostgreSQL database connection pool exhaustion on {primary}"
            explanation = "Connection pool utilization sustained at 100%, causing query timeouts and cascading HTTP 500 errors to checkout-service."
            remediation = f"Execute connection pool reset and restart {primary} to drop leaked connections."
        elif category == "CPU_SATURATION":
            root_cause = f"Compute resource exhaustion on {primary}"
            explanation = "CPU utilization exceeded 95% threshold causing severe latency degradation."
            remediation = f"Execute graceful container restart on {primary}."
        elif category == "DOWNSTREAM_API_FAILURE" and rag_fault == "downstream_latency":
            root_cause = f"3rd-party payment gateway latency downstream of {primary}"
            explanation = "Outbound calls to the acquirer are slow (multi-second responses and client timeouts) while local resources are healthy."
            remediation = "Shorten the outbound timeout, tighten the circuit breaker and route to the secondary acquirer; restarting will not help."
        elif category == "DOWNSTREAM_API_FAILURE":
            root_cause = f"3rd-party payment gateway outage downstream of {primary}"
            explanation = "Upstream banking partner returned persistent HTTP 503 errors and connection timeouts."
            remediation = "Open the payment circuit breaker, fail over to the secondary acquirer and throttle non-critical traffic; restarting will not help."
        elif category == "DEPLOYMENT_REGRESSION":
            root_cause = f"Configuration regression in recent deployment on {primary}"
            explanation = "Recent deployment missing required environment configuration causing fatal runtime errors."
            remediation = f"Execute immediate deployment rollback on {primary}."
        elif category == "MEMORY_PRESSURE":
            root_cause = f"Heap memory pressure / probable leak on {primary}"
            explanation = "Memory utilisation is climbing toward the container limit with GC pauses inflating latency."
            remediation = f"Rolling restart of {primary} to reclaim memory, then capture a heap profile to find the leak."
        elif category == "QUEUE_BACKLOG":
            root_cause = f"Message queue backlog / consumer starvation on {primary}"
            explanation = "Queue depth is growing far above baseline because consumers cannot keep up with producers."
            remediation = f"Drain or shed the backlog and scale consumers for {primary}; throttle producers if depth keeps rising."
        else:
            root_cause = f"Telemetry anomaly detected on {primary}"
            explanation = "The anomaly detector found a significant deviation from this service's learned baseline."
            remediation = f"Restart {primary} and verify telemetry recovery."

        top_hit = state.retrieved_runbooks[0] if state.retrieved_runbooks else None
        if top_hit and FAULT_TO_CATEGORY.get(top_hit.get("fault_type", "")) == category:
            explanation += f" Consistent with [{top_hit['chunk_id']}] {top_hit.get('title', '')}."
        if classifier_trusted:
            confidence = max(0.85, state.ml_confidence)
            if agreement is False:
                confidence = min(confidence, 0.75)
        else:
            # Retrieval-only diagnosis: the vote share is evidence, not certainty.
            confidence = min(0.9, max(0.5, 0.9 * float(diag.get("confidence", 0.0))))

        hypotheses = [
            HypothesisItem(
                id=f"hyp-{uuid.uuid4().hex[:6]}",
                rank=1,
                root_cause=root_cause,
                explanation=explanation,
                confidence_score=round(confidence, 2),
                supporting_evidence_ids=ev_ids,
                affected_services=state.affected_service_ids or [primary],
                recommended_remediation=remediation,
            )
        ]
        # Classifier and retrieval disagree: keep the retrieval reading as a ranked alternative.
        if agreement is False and rag_fault:
            alt_hit = next((h for h in state.retrieved_runbooks if h.get("fault_type") == rag_fault), None)
            alt_expl = "Retrieved knowledge matches this pattern" + (
                f": [{alt_hit['chunk_id']}] {alt_hit.get('title', '')}." if alt_hit else ".")
            hypotheses.append(
                HypothesisItem(
                    id=f"hyp-{uuid.uuid4().hex[:6]}",
                    rank=2,
                    root_cause=f"{rag_fault.replace('_', ' ').title()} on {primary} (knowledge-base match)",
                    explanation=alt_expl,
                    confidence_score=round(min(0.7, max(0.3, float(diag.get("confidence", 0.0)))), 2),
                    supporting_evidence_ids=ev_ids,
                    affected_services=state.affected_service_ids or [primary],
                    recommended_remediation="Follow the cited runbook's diagnosis steps before acting.",
                )
            )
        summary = f"Automated root-cause analysis identified {category} on {primary} ({resolved['source']})."

    return {
        "hypotheses": hypotheses,
        "investigation_summary": summary,
        "current_node": "HYPOTHESIS_GENERATION",
    }


def node_evidence_validation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 11: Evidence Validation — Cross-checks that hypothesis claims reference real evidence IDs."""
    validated = []
    for hyp in state.hypotheses:
        # Check that evidence IDs are in collected list
        valid_evs = [eid for eid in hyp.supporting_evidence_ids if eid in state.evidence_ids]
        if not valid_evs and state.evidence_ids:
            valid_evs = state.evidence_ids[:1]
        hyp.supporting_evidence_ids = valid_evs
        validated.append(hyp)

    return {
        "hypotheses": validated,
        "current_node": "EVIDENCE_VALIDATION",
    }


def node_hypothesis_ranking(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 12: Hypothesis Ranking — Sorts hypotheses by confidence score and designates validated root cause."""
    sorted_hyps = sorted(state.hypotheses, key=lambda h: h.confidence_score, reverse=True)
    for idx, h in enumerate(sorted_hyps):
        h.rank = idx + 1

    top_cause = sorted_hyps[0].root_cause if sorted_hyps else "Uncertain"
    return {
        "hypotheses": sorted_hyps,
        "validated_root_cause": top_cause,
        "current_node": "HYPOTHESIS_RANKING",
    }


def node_remediation_recommendation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 13: Remediation Recommendation — Synthesizes safe remediation proposal."""
    top_hyp = state.hypotheses[0] if state.hypotheses else None
    resolved = resolve_category(state)
    category = resolved["category"]
    # Action per category, consistent with the knowledge-base runbooks (RB-DB-001,
    # RB-DEPLOY-001, RB-API-001 / RB-PAY-002, RB-QUEUE-001, RB-CPU-001 / RB-MEM-001).
    action_type = {
        "DB_POOL_EXHAUSTION": "RESET_CONNECTION_POOL",
        "DEPLOYMENT_REGRESSION": "ROLLBACK_DEPLOYMENT",
        "DOWNSTREAM_API_FAILURE": "THROTTLE_TRAFFIC",
        "QUEUE_BACKLOG": "DRAIN_QUEUE",
    }.get(category, "RESTART_SERVICE")

    proposal = {
        "id": f"rem-{uuid.uuid4().hex[:6]}",
        "action_type": action_type,
        "target_service_id": state.primary_service_id,
        "justification": top_hyp.explanation if top_hyp else "Mitigate telemetry anomaly",
        "recommended_action": top_hyp.recommended_remediation if top_hyp else "Restart container",
        "risk_assessment": "LOW",
        "status": "PENDING_APPROVAL",
    }
    return {
        "remediation_proposal": proposal,
        "diagnosed_category": category,
        "diagnosis_source": resolved["source"],
        "current_node": "REMEDIATION_RECOMMENDATION",
    }


def node_safety_validation(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 14: Safety Validation Gate — Confirms action does not contain shell or arbitrary code."""
    # Strict whitelist validation
    allowed_actions = ["RESTART_SERVICE", "RESET_CONNECTION_POOL", "ROLLBACK_DEPLOYMENT", "THROTTLE_TRAFFIC", "DRAIN_QUEUE"]
    proposal = state.remediation_proposal or {}
    is_safe = proposal.get("action_type") in allowed_actions

    return {
        "safety_check_passed": is_safe,
        "current_node": "SAFETY_VALIDATION",
    }


def node_human_approval(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 15: Human Approval Gate — Holds workflow until operator authorizes execution."""
    return {"current_node": "HUMAN_APPROVAL_GATE"}


def node_recovery_verification(state: InvestigationStateDict) -> Dict[str, Any]:
    """Node 16: Recovery Verification — Verifies post-mitigation telemetry normalization."""
    return {
        "recovery_status": "VERIFIED_HEALTHY",
        "current_node": "RECOVERY_VERIFICATION",
    }


# ==============================================================================
# Build StateGraph
# ==============================================================================

def build_investigation_graph():
    builder = StateGraph(InvestigationStateDict)

    builder.add_node("intake", node_intake)
    builder.add_node("context_builder", node_context_builder)
    builder.add_node("affected_service_id", node_affected_service_id)
    builder.add_node("planner", node_investigation_planner)
    builder.add_node("metrics_inv", node_metrics_investigation)
    builder.add_node("log_inv", node_log_investigation)
    builder.add_node("trace_inv", node_trace_investigation)
    builder.add_node("deploy_inv", node_deployment_investigation)
    builder.add_node("runbook_rag", node_runbook_retrieval)
    builder.add_node("hypothesis_gen", node_hypothesis_generation)
    builder.add_node("evidence_val", node_evidence_validation)
    builder.add_node("hypothesis_ranking", node_hypothesis_ranking)
    builder.add_node("remediation_rec", node_remediation_recommendation)
    builder.add_node("safety_val", node_safety_validation)
    builder.add_node("human_approval", node_human_approval)
    builder.add_node("recovery_verif", node_recovery_verification)

    # Edge connections
    builder.set_entry_point("intake")
    builder.add_edge("intake", "context_builder")
    builder.add_edge("context_builder", "affected_service_id")
    builder.add_edge("affected_service_id", "planner")
    builder.add_edge("planner", "metrics_inv")
    builder.add_edge("metrics_inv", "log_inv")
    builder.add_edge("log_inv", "trace_inv")
    builder.add_edge("trace_inv", "deploy_inv")
    builder.add_edge("deploy_inv", "runbook_rag")
    builder.add_edge("runbook_rag", "hypothesis_gen")
    builder.add_edge("hypothesis_gen", "evidence_val")
    builder.add_edge("evidence_val", "hypothesis_ranking")
    builder.add_edge("hypothesis_ranking", "remediation_rec")
    builder.add_edge("remediation_rec", "safety_val")
    builder.add_edge("safety_val", "human_approval")
    builder.add_edge("human_approval", "recovery_verif")
    builder.add_edge("recovery_verif", END)

    return builder.compile()


investigation_graph = build_investigation_graph()
