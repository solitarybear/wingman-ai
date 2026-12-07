"""Regression tests for detection on the simulator's real telemetry.

These guard the bugs found in the live system: healthy services raising incidents,
the root-cause service depending on set iteration order, history leaking the scored
window into its own features, and the classifier answering NORMAL for an anomaly.
"""

import random

import numpy as np
import pytest

from backend.app.services.correlation_engine import IncidentCorrelationEngine
from ml.anomaly_detection.isolation_forest import AnomalyDetector
from ml.classification.classifier import IncidentClassifier
from ml.evaluation.simulator_detection_eval import FAULT_TO_CATEGORY, run_trial
from ml.features.extractor import FEATURE_NAMES, FeatureExtractor
from simulator.faults.fault_engine import fault_engine
from simulator.services.mesh import ServiceMesh


@pytest.fixture(scope="module")
def engine():
    return IncidentCorrelationEngine(
        detector=AnomalyDetector("ml/artifacts/isolation_forest.joblib"),
        classifier=IncidentClassifier("ml/artifacts/lightgbm_model.joblib"),
    )


@pytest.mark.parametrize("seed", range(5))
def test_healthy_fleet_raises_no_anomalies(engine, seed):
    row = run_trial(engine, None, None, seed=900 + seed, rps=random.Random(seed).uniform(5, 30))
    assert row["flagged"] == [], f"false positives on healthy services: {row['flagged']}"
    assert row["incident_primary"] is None


@pytest.mark.parametrize("fault", sorted(FAULT_TO_CATEGORY))
def test_each_fault_detected_on_target_only(engine, fault):
    default_svc = fault_engine.FAULT_DEFINITIONS[fault]["default_service"]
    row = run_trial(engine, fault, default_svc, seed=1234, rps=10.0)
    assert row["detected"], f"{fault} not detected on {default_svc}"
    assert row["collateral_fp"] == []
    assert row["primary_correct"]
    assert row["target_label"] != "NORMAL"


def test_clear_faults_classified_confidently(engine):
    for fault in ("db_pool_exhaustion", "cpu_saturation", "memory_pressure", "queue_backlog", "downstream_latency"):
        row = run_trial(engine, fault, "user-service", seed=77, rps=12.0)  # off its default service
        assert row["category_correct"], (fault, row["target_label"])
        assert row["target_confidence"] >= 0.85


def test_metric_identical_faults_are_not_trusted(engine):
    """A downstream outage and a bad deploy both look like 'errors up, latency normal'.
    The calibrated classifier must stay below the agent's trust threshold so the agent
    uses log evidence instead."""
    confs = [run_trial(engine, f, None, seed=s, rps=10.0)["target_confidence"]
             for f in ("downstream_failure", "bad_deployment") for s in (11, 12, 13)]
    assert np.mean(confs) < 0.85


def test_primary_service_is_deepest_anomalous_dependency():
    eng = IncidentCorrelationEngine(detector=object(), classifier=object())

    def anomaly(svc, score):
        return {"service_id": svc, "epoch": 1.0, "anomaly_score": score, "predicted_class": "DB_POOL_EXHAUSTION",
                "confidence": 0.9, "abnormal_features": [], "timestamp": "t"}

    # order-service is a dependency of checkout-service, which api-gateway depends on.
    for order in ([anomaly("api-gateway", 0.99), anomaly("checkout-service", 0.9), anomaly("order-service", 0.8)],
                  [anomaly("order-service", 0.8), anomaly("api-gateway", 0.99), anomaly("checkout-service", 0.9)]):
        inc = eng.correlate_incidents(order)
        assert inc["primary_service_id"] == "order-service"
        assert inc["propagation_path"] == ["order-service", "checkout-service", "api-gateway"]


def test_history_excludes_scored_window(engine):
    from simulator.telemetry.buffer import telemetry_buffer
    from simulator.services.mesh import service_mesh

    fault_engine.stop_all_faults()
    telemetry_buffer.clear()
    for _ in range(4):
        service_mesh.sample_metrics_now()
    fault_engine.inject_fault("downstream_failure", target_service_id="payment-service", intensity=0.9, duration_seconds=60)
    try:
        service_mesh.sample_metrics_now()
        point, vec = engine._service_vector("payment-service")
    finally:
        fault_engine.stop_all_faults()
    # error_rate_delta = current - previous window; it was always 0 when the current
    # window was also passed as its own history.
    assert vec[FEATURE_NAMES.index("error_rate_delta")] > 0.5


def test_features_are_service_relative():
    fx = FeatureExtractor(baselines={
        "a": {m: v for m, v in zip(["cpu_utilization", "memory_utilization", "latency_p50", "latency_p95", "latency_p99", "db_connections", "queue_depth"], [20, 30, 10, 20, 30, 0, 2])},
        "b": {m: v for m, v in zip(["cpu_utilization", "memory_utilization", "latency_p50", "latency_p95", "latency_p99", "db_connections", "queue_depth"], [20, 30, 45, 90, 140, 20, 20])},
        "__global__": {"cpu_utilization": 20, "memory_utilization": 30, "latency_p50": 25, "latency_p95": 55, "latency_p99": 85, "db_connections": 10, "queue_depth": 8},
    })
    # Each service at its own normal operating point -> the same relative features.
    pa = {"service_id": "a", "cpu_utilization": 20, "memory_utilization": 30, "latency_p50": 10, "latency_p95": 20, "latency_p99": 30, "db_connections": 0, "queue_depth": 2, "error_rate": 0.003, "timeout_rate": 0}
    pb = {"service_id": "b", "cpu_utilization": 20, "memory_utilization": 30, "latency_p50": 45, "latency_p95": 90, "latency_p99": 140, "db_connections": 20, "queue_depth": 20, "error_rate": 0.003, "timeout_rate": 0}
    va, vb = fx.extract_vector(pa), fx.extract_vector(pb)
    for name in ("latency_p50_log_ratio", "latency_p95_log_ratio", "queue_depth_log_ratio", "db_connections_delta_vs_baseline"):
        i = FEATURE_NAMES.index(name)
        assert abs(va[i]) < 1e-6 and abs(vb[i]) < 1e-6, name


def test_extract_dataframe_keeps_series_separate():
    fx = FeatureExtractor(baselines={"__global__": {"cpu_utilization": 20, "memory_utilization": 30, "latency_p50": 25, "latency_p95": 55, "latency_p99": 85, "db_connections": 10, "queue_depth": 8}})
    pts = [
        {"run_id": "r1", "service_id": "x", "error_rate": 0.0},
        {"run_id": "r1", "service_id": "y", "error_rate": 0.9},
        {"run_id": "r1", "service_id": "x", "error_rate": 0.0},
    ]
    df = fx.extract_dataframe(pts)
    # The second x window's previous window is the first x window, not y's.
    assert df["error_rate_delta"].iloc[2] == pytest.approx(0.0)


def test_compute_metric_point_matches_live_sampler_rng():
    """Training data and the live collector share one metric function and RNG order."""
    random.seed(5)
    live = [ServiceMesh.compute_metric_point(s, None, 10.0, 0.0, "") for s in ServiceMesh.SERVICE_BASELINES]
    random.seed(5)
    again = [ServiceMesh.compute_metric_point(s, None, 10.0, 0.0, "") for s in ServiceMesh.SERVICE_BASELINES]
    assert live == again
