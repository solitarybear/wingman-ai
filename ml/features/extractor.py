"""Service-relative telemetry features.

Every service has its own normal operating point (api-gateway holds no database
connections, order-service always has ~20 queued jobs, payment-service's p50 is
45 ms). Scoring raw values against one fleet-wide notion of "normal" made healthy
services look anomalous, so features are expressed relative to a **per-service
baseline learned from healthy telemetry** (`ml/artifacts/service_baselines.json`),
plus a few absolute signals where the absolute value is what matters (CPU,
memory and connection-pool saturation, error and timeout fractions).

Features are traffic-volume invariant on purpose: request rate is set by the
operator and is not a fault signal for these models.

``history_points`` must be the windows *before* ``current_point`` (oldest first),
the same at training and at serving time.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

FEATURE_SET_VERSION = "v2-service-relative"

FEATURE_NAMES = [
    "cpu_utilization",
    "memory_utilization",
    "cpu_delta_vs_baseline",
    "memory_delta_vs_baseline",
    "error_rate",
    "latency_p50_log_ratio",
    "latency_p95_log_ratio",
    "latency_p99_log_ratio",
    "db_connections",
    "db_connections_delta_vs_baseline",
    "queue_depth_log_ratio",
    "timeout_rate",
    "latency_dispersion_ratio",
    "error_rate_delta",
    "latency_p95_onset_log_ratio",
    "saturation_max",
]

# Which raw metric an operator should look at when a feature is abnormal.
FEATURE_TO_METRIC = {
    "cpu_utilization": "cpu_utilization",
    "memory_utilization": "memory_utilization",
    "cpu_delta_vs_baseline": "cpu_utilization",
    "memory_delta_vs_baseline": "memory_utilization",
    "error_rate": "error_rate",
    "latency_p50_log_ratio": "latency_p50",
    "latency_p95_log_ratio": "latency_p95",
    "latency_p99_log_ratio": "latency_p99",
    "db_connections": "db_connections",
    "db_connections_delta_vs_baseline": "db_connections",
    "queue_depth_log_ratio": "queue_depth",
    "timeout_rate": "timeout_rate",
    "latency_dispersion_ratio": "latency_p95",
    "error_rate_delta": "error_rate",
    "latency_p95_onset_log_ratio": "latency_p95",
    "saturation_max": "db_connections",
}

BASELINE_METRICS = ["cpu_utilization", "memory_utilization", "latency_p50", "latency_p95", "latency_p99", "db_connections", "queue_depth"]
GLOBAL_KEY = "__global__"
DEFAULT_BASELINE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "artifacts", "service_baselines.json")

# Used only if no learned profile exists yet (fresh checkout before training).
_FALLBACK_GLOBAL = {
    "cpu_utilization": 20.0, "memory_utilization": 35.0, "latency_p50": 25.0, "latency_p95": 55.0,
    "latency_p99": 85.0, "db_connections": 12.0, "queue_depth": 8.0,
}


def learn_baselines(points: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """Median of each metric per service over healthy windows, plus a fleet-wide fallback."""
    df = pd.DataFrame(points)
    out: Dict[str, Dict[str, float]] = {}
    for svc, g in df.groupby("service_id"):
        out[str(svc)] = {m: round(float(g[m].median()), 4) for m in BASELINE_METRICS}
    out[GLOBAL_KEY] = {m: round(float(df[m].median()), 4) for m in BASELINE_METRICS}
    return out


def _log_ratio(value: float, base: float, floor: float = 1.0) -> float:
    return math.log((max(value, 0.0) + floor) / (max(base, 0.0) + floor))


class FeatureExtractor:
    def __init__(self, baselines: Optional[Dict[str, Dict[str, float]]] = None, baseline_path: str = DEFAULT_BASELINE_PATH):
        self.baseline_path = baseline_path
        self._baselines = baselines

    # ------------------------------------------------------------ baselines
    @property
    def baselines(self) -> Dict[str, Dict[str, float]]:
        if self._baselines is None:
            self._baselines = self._load(self.baseline_path)
        return self._baselines

    @staticmethod
    def _load(path: str) -> Dict[str, Dict[str, float]]:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        return {GLOBAL_KEY: dict(_FALLBACK_GLOBAL)}

    def set_baselines(self, baselines: Dict[str, Dict[str, float]]) -> None:
        self._baselines = baselines

    def save_baselines(self, path: Optional[str] = None) -> str:
        path = path or self.baseline_path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.baselines, fh, indent=2, sort_keys=True)
        return path

    def baseline_for(self, service_id: str) -> Dict[str, float]:
        b = self.baselines
        return b.get(service_id) or b.get(GLOBAL_KEY) or _FALLBACK_GLOBAL

    # ------------------------------------------------------------ features
    def extract_vector(self, current_point: Dict[str, Any], history_points: Optional[List[Dict[str, Any]]] = None) -> np.ndarray:
        history = history_points or []
        base = self.baseline_for(current_point.get("service_id", ""))

        def g(key: str, default: float) -> float:
            v = current_point.get(key)
            return float(default if v is None else v)

        cpu = g("cpu_utilization", base["cpu_utilization"])
        mem = g("memory_utilization", base["memory_utilization"])
        err = g("error_rate", 0.003)
        p50 = g("latency_p50", base["latency_p50"])
        p95 = g("latency_p95", base["latency_p95"])
        p99 = g("latency_p99", base["latency_p99"])
        db = g("db_connections", base["db_connections"])
        queue = g("queue_depth", base["queue_depth"])
        timeout = g("timeout_rate", 0.0)

        if history:
            prev = history[-1]
            err_delta = err - float(prev.get("error_rate", err))
            prev_p95 = [float(p.get("latency_p95", p95)) for p in history[-5:]]
            p95_onset = _log_ratio(p95, float(np.mean(prev_p95)))
        else:
            err_delta = 0.0
            p95_onset = 0.0

        vector = [
            cpu,
            mem,
            cpu - base["cpu_utilization"],
            mem - base["memory_utilization"],
            err,
            _log_ratio(p50, base["latency_p50"]),
            _log_ratio(p95, base["latency_p95"]),
            _log_ratio(p99, base["latency_p99"]),
            db,
            db - base["db_connections"],
            _log_ratio(queue, base["queue_depth"]),
            timeout,
            p95 / (p50 + 1e-4),
            err_delta,
            p95_onset,
            max(cpu, mem, db) / 100.0,
        ]
        return np.array(vector, dtype=np.float32)

    def extract_dataframe(self, points: List[Dict[str, Any]], history_window: int = 10) -> pd.DataFrame:
        """Vectorise a list of windows. History is taken per (run_id, service_id) series,
        in the order given, so interleaved services or runs never leak into each other."""
        series_hist: Dict[Any, List[Dict[str, Any]]] = {}
        vectors = []
        for pt in points:
            key = (pt.get("run_id"), pt.get("service_id"))
            hist = series_hist.setdefault(key, [])
            vectors.append(self.extract_vector(pt, hist[-history_window:]))
            hist.append(pt)
        return pd.DataFrame(vectors, columns=FEATURE_NAMES)


feature_extractor = FeatureExtractor()
