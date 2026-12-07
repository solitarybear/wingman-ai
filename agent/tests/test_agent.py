import pytest
from agent.tools.diagnostic_tools import diagnostic_tools
from agent.retrieval.runbook_rag import runbook_rag
from agent.graph.investigation_graph import investigation_graph
from agent.state.investigation_state import InvestigationStateDict


def test_diagnostic_tools():
    from simulator.telemetry.buffer import telemetry_buffer, ServiceMetricPoint
    import time
    telemetry_buffer.record_metric(ServiceMetricPoint(
        timestamp="2026-11-11T09:00:00Z",
        epoch=time.time(),
        service_id="checkout-service",
        cpu_utilization=25.0,
        memory_utilization=38.0,
        request_rate=15.0,
        error_rate=0.001,
        latency_p50=25.0,
        latency_p95=50.0,
        latency_p99=80.0,
        db_connections=12.0,
        queue_depth=5.0,
        timeout_rate=0.0
    ))
    metrics = diagnostic_tools.get_service_metrics("checkout-service", limit=10)
    assert metrics["status"] == "OK"
    assert metrics["service_id"] == "checkout-service"

    svc_map = diagnostic_tools.get_service_map()
    assert "dependencies" in svc_map
    assert "checkout-service" in svc_map["dependencies"]


def test_runbook_rag_hybrid_retrieval():
    results = runbook_rag.retrieve("connection pool saturated timeout", service_id="order-service", top_k=2)
    assert len(results) > 0
    top = results[0]
    assert "relevance_score" in top
    assert "citation" in top
    assert "order-service" in top["service"] or "RB-DB-001" in top["doc_id"]


def test_langgraph_workflow_execution():
    state = InvestigationStateDict(
        incident_id="inc-test-001",
        title="Test Incident Investigation",
        primary_service_id="order-service",
        affected_service_ids=["order-service", "checkout-service"],
        severity="P1_CRITICAL",
        detected_at="2026-11-11T09:00:00Z",
        anomaly_score=0.91,
        predicted_category="DB_POOL_EXHAUSTION",
        ml_confidence=0.97,
        abnormal_features=[{"feature": "db_connections", "value": 99.0, "deviation_sigma": 4.5}],
    )

    final_state = investigation_graph.invoke(state)

    assert final_state["current_node"] == "RECOVERY_VERIFICATION"
    assert len(final_state["hypotheses"]) > 0
    top_hyp = final_state["hypotheses"][0]
    assert top_hyp.confidence_score >= 0.8
    assert len(top_hyp.supporting_evidence_ids) > 0
    assert final_state["remediation_proposal"] is not None
    assert final_state["safety_check_passed"] is True


def test_graph_uses_evidence_query_and_records_retrieval():
    state = InvestigationStateDict(
        incident_id="inc-test-rag",
        title="RAG wiring",
        primary_service_id="order-service",
        severity="P1_CRITICAL",
        detected_at="2026-12-07T09:00:00Z",
        predicted_category="DB_POOL_EXHAUSTION",
        ml_confidence=0.95,
    )
    final_state = investigation_graph.invoke(state)
    retrieval = final_state["retrieval"]
    assert "query" in retrieval and "diagnosis" in retrieval
    # The query must come from evidence, never from the classifier label.
    assert "DB_POOL_EXHAUSTION" not in retrieval["query"]
    assert final_state["retrieved_runbooks"], "retrieved chunks are attached to the state"


def test_low_confidence_classifier_defers_to_retrieval(monkeypatch):
    import agent.graph.investigation_graph as g

    def fake_retrieval(service_id, logs, metrics):
        hit = {"chunk_id": "RB-API-001#symptoms", "doc_type": "runbook", "fault_type": "downstream_latency",
               "title": "Downstream API Latency and Timeouts", "content": "...", "rank": 1}
        return {"query": "payment-service: p95 latency 3800ms", "hits": [hit], "mode_used": "hybrid",
                "mode_requested": "hybrid", "latency_ms": 1.0,
                "diagnosis": {"fault_type": "downstream_latency", "confidence": 0.9, "votes": {}}}

    monkeypatch.setattr(g, "retrieve_knowledge", fake_retrieval)
    state = InvestigationStateDict(
        incident_id="inc-test-lowconf", title="t", primary_service_id="payment-service",
        severity="P2_HIGH", detected_at="2026-12-07T09:00:00Z",
        predicted_category="UNKNOWN", ml_confidence=0.2,
    )
    final_state = g.investigation_graph.invoke(state)
    top = final_state["hypotheses"][0]
    assert "latency" in top.root_cause.lower()
    assert "RB-API-001#symptoms" in top.explanation
    assert "knowledge retrieval" in final_state["investigation_summary"]
    # Retrieval-only diagnosis: not reported as agreement, confidence capped,
    # and the action matches the runbook (throttle, not restart, for downstream latency).
    assert "agree" not in final_state["investigation_summary"]
    assert top.confidence_score <= 0.9
    assert final_state["remediation_proposal"]["action_type"] == "THROTTLE_TRAFFIC"
