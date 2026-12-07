"""Detection + classification evaluated on the simulator's own telemetry.

The original ML evaluation scored the models on the same hand-written synthetic
distribution they were trained on. This harness instead drives the real
`ServiceMesh.sample_metrics_now()` path the backend runs every 5 s and the real
`IncidentCorrelationEngine`, and measures what an operator would see:

* healthy trials      - no fault; any anomaly is a false alarm
* fault trials        - one fault on one service; we score
    - detection        : target service flagged
    - collateral FPs   : non-target services flagged (the simulator only degrades
                         the target's metrics, so every other flag is a false alarm)
    - primary correct  : correlation engine picked the target as primary service
    - category correct : classifier label on the target == ground-truth category

Faults are injected both on their default service and on a random other service,
because the Fault Lab lets operators target any service.

``--with-agent`` additionally drives synthetic traffic (so the fault produces logs),
runs the full LangGraph investigation on each detected incident (deterministic
path, no LLM), and scores the agent's final category, i.e. classifier + retrieval.

    PYTHONPATH=. python -m ml.evaluation.simulator_detection_eval [--trials 10] [--seed-offset 20000]
"""

from __future__ import annotations

import argparse
import json
import os
import random
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

from simulator.faults.fault_engine import fault_engine
from simulator.services.mesh import ServiceMesh, service_mesh
from simulator.telemetry.buffer import telemetry_buffer

FAULT_TO_CATEGORY = {
    "db_pool_exhaustion": "DB_POOL_EXHAUSTION",
    "cpu_saturation": "CPU_SATURATION",
    "memory_pressure": "MEMORY_PRESSURE",
    "downstream_latency": "DOWNSTREAM_API_FAILURE",
    "downstream_failure": "DOWNSTREAM_API_FAILURE",
    "queue_backlog": "QUEUE_BACKLOG",
    "bad_deployment": "DEPLOYMENT_REGRESSION",
}
FAULTS = list(FAULT_TO_CATEGORY)
SERVICES = list(ServiceMesh.SERVICE_BASELINES)

WARMUP_WINDOWS = 6   # 30 s of healthy telemetry before the fault
FAULT_WINDOWS = 3    # scan 15 s after onset
TRUST_THRESHOLD = 0.85  # = agent.graph.investigation_graph.CLASSIFIER_TRUST_THRESHOLD
INTENSITY_RANGE = (0.5, 1.0)


def _run_windows(n: int) -> None:
    for _ in range(n):
        service_mesh.sample_metrics_now()


def _investigate(incident: Dict[str, Any]) -> Dict[str, Any]:
    from agent.graph.investigation_graph import investigation_graph
    from agent.state.investigation_state import InvestigationStateDict

    a0 = incident["anomalies"][0]
    state = InvestigationStateDict(
        incident_id="eval", title=incident["title"], primary_service_id=incident["primary_service_id"],
        affected_service_ids=incident["affected_service_ids"], severity=incident["severity"],
        detected_at=incident["detected_at"], anomaly_score=a0["anomaly_score"],
        predicted_category=incident["predicted_category"], ml_confidence=incident["ml_confidence"],
        abnormal_features=a0["abnormal_features"],
    )
    final = investigation_graph.invoke(state)
    from agent.graph.investigation_graph import FAULT_TO_CATEGORY as AGENT_MAP

    rag_fault = ((final.get("retrieval") or {}).get("diagnosis") or {}).get("fault_type")
    return {"category": final.get("diagnosed_category"), "source": final.get("diagnosis_source"),
            "action": (final.get("remediation_proposal") or {}).get("action_type"),
            "rag_category": AGENT_MAP.get(rag_fault or ""), "rag_fault": rag_fault}


def run_trial(engine, fault_type: Optional[str], target: Optional[str], seed: int, rps: float,
              with_agent: bool = False) -> Dict[str, Any]:
    random.seed(seed)
    rng = random.Random(seed)
    intensity = round(rng.uniform(*INTENSITY_RANGE), 2)
    fault_engine.stop_all_faults()
    telemetry_buffer.clear()
    old_rps = service_mesh.target_rps
    service_mesh.set_traffic_rps(rps)
    try:
        _run_windows(WARMUP_WINDOWS)
        fault = None
        if fault_type:
            fault = fault_engine.inject_fault(fault_type, target_service_id=target, intensity=intensity, duration_seconds=600)
        if with_agent:
            import asyncio
            from agent.evaluation.incident_simulation import _drive
            asyncio.run(_drive(120))
        _run_windows(FAULT_WINDOWS)
        anomalies = engine.scan_for_anomalies()
        incident = engine.correlate_incidents(anomalies) if anomalies else None
        agent = _investigate(incident) if (with_agent and incident) else None
    finally:
        fault_engine.stop_all_faults()
        service_mesh.set_traffic_rps(old_rps)

    flagged = {a["service_id"]: a for a in anomalies}
    out: Dict[str, Any] = {
        "seed": seed, "fault_type": fault_type, "intensity": intensity, "rps": round(rps, 1),
        "flagged": sorted(flagged),
        "incident_primary": incident["primary_service_id"] if incident else None,
        "incident_category": incident["predicted_category"] if incident else None,
        "incident_confidence": incident["ml_confidence"] if incident else None,
        "agent": agent,
    }
    if fault:
        tgt = fault.target_service_id
        truth = FAULT_TO_CATEGORY[fault_type]
        a = flagged.get(tgt)
        # Classifier output on the target even if the detector missed it, to separate the two errors.
        cls = {"predicted_class": a["predicted_class"], "confidence": a["confidence"]} if a else engine.classify_service(tgt)
        target_label = cls["predicted_class"]
        out.update({
            "target": tgt,
            "truth": truth,
            "detected": a is not None,
            "collateral_fp": sorted(s for s in flagged if s != tgt),
            "primary_correct": bool(incident and incident["primary_service_id"] == tgt),
            "target_label": target_label,
            "target_confidence": cls["confidence"],
            "category_correct": target_label == truth,
            "agent_category_correct": (agent["category"] == truth) if agent else None,
            "incident_correct": bool(incident and incident["primary_service_id"] == tgt and incident["predicted_category"] == truth),
        })
    return out


def evaluate(engine, trials: int = 10, seed_offset: int = 20000, with_agent: bool = False) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    rng = random.Random(seed_offset)
    seed = seed_offset
    # Healthy: vary traffic level, since operators can change it in Settings.
    for _ in range(trials * len(FAULTS)):
        seed += 1
        rows.append({"kind": "healthy", **run_trial(engine, None, None, seed, rps=rng.uniform(5, 30), with_agent=False)})
    for fault in FAULTS:
        default_svc = fault_engine.FAULT_DEFINITIONS[fault]["default_service"]
        for t in range(trials):
            seed += 1
            rows.append({"kind": "fault_default_target", **run_trial(engine, fault, default_svc, seed, rps=rng.uniform(5, 30), with_agent=with_agent)})
            seed += 1
            other = rng.choice([s for s in SERVICES if s != default_svc])
            rows.append({"kind": "fault_other_target", **run_trial(engine, fault, other, seed, rps=rng.uniform(5, 30), with_agent=with_agent)})
    return summarise(rows)


def _rate(xs) -> float:
    xs = list(xs)
    return round(sum(xs) / len(xs), 4) if xs else 0.0


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    healthy = [r for r in rows if r["kind"] == "healthy"]
    per_service_fp = Counter(s for r in healthy for s in r["flagged"])
    summary: Dict[str, Any] = {
        "healthy": {
            "trials": len(healthy),
            "false_alarm_trial_rate": _rate(bool(r["flagged"]) for r in healthy),
            "false_incident_rate": _rate(r["incident_primary"] is not None for r in healthy),
            "service_false_positive_rate": {s: round(per_service_fp[s] / len(healthy), 4) for s in SERVICES} if healthy else {},
        }
    }
    for kind in ("fault_default_target", "fault_other_target"):
        fr = [r for r in rows if r["kind"] == kind]
        by_fault = defaultdict(list)
        for r in fr:
            by_fault[r["fault_type"]].append(r)
        confusion = Counter((r["truth"], r["target_label"]) for r in fr)
        summary[kind] = {
            "trials": len(fr),
            "detection_rate": _rate(r["detected"] for r in fr),
            "trials_with_collateral_fp": _rate(bool(r["collateral_fp"]) for r in fr),
            "mean_collateral_fp_services": round(sum(len(r["collateral_fp"]) for r in fr) / max(1, len(fr)), 3),
            "primary_service_accuracy": _rate(r["primary_correct"] for r in fr),
            "category_accuracy": _rate(r["category_correct"] for r in fr),
            "incident_fully_correct": _rate(r["incident_correct"] for r in fr),
            "classifier_trusted_rate": _rate(r["target_confidence"] >= TRUST_THRESHOLD for r in fr),
            "accuracy_when_trusted": _rate(r["category_correct"] for r in fr if r["target_confidence"] >= TRUST_THRESHOLD),
            "accuracy_when_not_trusted": _rate(r["category_correct"] for r in fr if r["target_confidence"] < TRUST_THRESHOLD),
            "agent_category_accuracy": _rate(r["agent_category_correct"] for r in fr if r["agent_category_correct"] is not None)
            if any(r["agent_category_correct"] is not None for r in fr) else None,
            "by_fault": {
                f: {
                    "detection": _rate(r["detected"] for r in rs),
                    "category": _rate(r["category_correct"] for r in rs),
                    "mean_confidence": round(sum(r["target_confidence"] for r in rs) / len(rs), 3),
                    "agent_category": _rate(r["agent_category_correct"] for r in rs if r["agent_category_correct"] is not None)
                    if any(r["agent_category_correct"] is not None for r in rs) else None,
                    "primary": _rate(r["primary_correct"] for r in rs),
                    "labels": dict(Counter(r["target_label"] for r in rs)),
                }
                for f, rs in by_fault.items()
            },
            "confusion": [{"truth": t, "predicted": p, "n": n} for (t, p), n in sorted(confusion.items())],
        }
    summary["rows"] = rows
    return summary


def print_summary(name: str, s: Dict[str, Any]) -> None:
    h = s["healthy"]
    print(f"\n=== {name} ===")
    print(f"healthy: false-alarm trials {h['false_alarm_trial_rate']:.1%}, false incidents {h['false_incident_rate']:.1%}")
    print("  per-service FP: " + ", ".join(f"{k} {v:.0%}" for k, v in h["service_false_positive_rate"].items()))
    for kind in ("fault_default_target", "fault_other_target"):
        f = s[kind]
        print(f"{kind}: detect {f['detection_rate']:.1%} | collateral-FP trials {f['trials_with_collateral_fp']:.1%} "
              f"(mean {f['mean_collateral_fp_services']}) | primary {f['primary_service_accuracy']:.1%} | "
              f"category {f['category_accuracy']:.1%} | fully correct {f['incident_fully_correct']:.1%}")
        print(f"   classifier trusted {f['classifier_trusted_rate']:.1%} (acc {f['accuracy_when_trusted']:.1%}; "
              f"untrusted acc {f['accuracy_when_not_trusted']:.1%})"
              + (f" | agent final category {f['agent_category_accuracy']:.1%}" if f["agent_category_accuracy"] is not None else ""))
        for ft, b in f["by_fault"].items():
            ag = f" agent {b['agent_category']:.0%}" if b["agent_category"] is not None else ""
            print(f"   {ft:20s} detect {b['detection']:.0%} cat {b['category']:.0%} conf {b['mean_confidence']:.2f}{ag} primary {b['primary']:.0%} {b['labels']}")


def main(argv=None) -> Dict[str, Any]:
    from backend.app.services.correlation_engine import IncidentCorrelationEngine
    from ml.anomaly_detection.isolation_forest import AnomalyDetector
    from ml.classification.classifier import IncidentClassifier

    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--seed-offset", type=int, default=20000)
    ap.add_argument("--anomaly-model", default="ml/artifacts/isolation_forest.joblib")
    ap.add_argument("--classifier-model", default="ml/artifacts/lightgbm_model.joblib")
    ap.add_argument("--out", default="benchmarks/results/detection_benchmark.json")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--with-agent", action="store_true", help="also run the LangGraph investigation (deterministic, no LLM)")
    ap.add_argument("--intensity", nargs=2, type=float, default=[0.5, 1.0], metavar=("LO", "HI"))
    args = ap.parse_args(argv)
    globals()["INTENSITY_RANGE"] = tuple(args.intensity)
    if args.with_agent:
        from agent.tools.gemini_service import gemini_service
        if gemini_service.is_configured:
            raise SystemExit("Unset GEMINI_API_KEY: the agent stage measures the deterministic classifier + retrieval path.")

    engine = IncidentCorrelationEngine(
        detector=AnomalyDetector(args.anomaly_model),
        classifier=IncidentClassifier(args.classifier_model),
    )
    s = evaluate(engine, trials=args.trials, seed_offset=args.seed_offset, with_agent=args.with_agent)
    print_summary(os.path.basename(args.anomaly_model) + " + " + os.path.basename(args.classifier_model), s)
    if not args.no_write:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"config": {"trials_per_fault": args.trials, "seed_offset": args.seed_offset,
                                  "intensity_range": list(args.intensity), "with_agent": args.with_agent,
                                  "trust_threshold": TRUST_THRESHOLD},
                       **{k: v for k, v in s.items() if k != "rows"}}, fh, indent=2)
        print(f"wrote {args.out}")
    return s


if __name__ == "__main__":
    main()
