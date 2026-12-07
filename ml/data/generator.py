"""Training / evaluation data sourced from the service-mesh simulator itself.

Earlier versions hand-wrote one fleet-wide "normal" distribution and one signature
per fault class. That drifted from what the simulator actually emits (per-service
baselines, a downstream *latency* fault with a low error rate, ...), so a model
scoring ~100% offline raised a false incident on every healthy scan in the live
system (see `ml/evaluation/simulator_detection_eval.py`).

Now each experiment run replays the exact per-window metric function the live
collector uses (`ServiceMesh.compute_metric_point`): a stretch of healthy windows
for all six services, then a fault on one randomly chosen service. Every row is a
(run, service, window). Only the faulted service's windows after onset carry the
fault label; everything else is NORMAL. Fault targets are randomised across all
services so the classifier learns service-independent signatures.
"""

from __future__ import annotations

import random
import time
from collections import namedtuple
from dataclasses import asdict
from typing import Dict, List, Optional, Sequence

import pandas as pd

from ml.classification.classifier import REV_CLASS_MAPPING
from simulator.services.mesh import ServiceMesh

SIM_FAULT_TO_CATEGORY: Dict[str, str] = {
    "db_pool_exhaustion": "DB_POOL_EXHAUSTION",
    "cpu_saturation": "CPU_SATURATION",
    "memory_pressure": "MEMORY_PRESSURE",
    "downstream_latency": "DOWNSTREAM_API_FAILURE",
    "downstream_failure": "DOWNSTREAM_API_FAILURE",
    "queue_backlog": "QUEUE_BACKLOG",
    "bad_deployment": "DEPLOYMENT_REGRESSION",
}
SERVICES: List[str] = list(ServiceMesh.SERVICE_BASELINES)

_Fault = namedtuple("_Fault", "fault_type intensity")


def _run(run_id: str, fault_type: Optional[str], target: Optional[str], intensity: float,
         n_windows: int, onset: int, rps: float, t0: float) -> List[dict]:
    rows = []
    category = SIM_FAULT_TO_CATEGORY.get(fault_type or "", "NORMAL")
    for w in range(n_windows):
        epoch = t0 + 5.0 * w
        for svc in SERVICES:
            active = _Fault(fault_type, intensity) if (fault_type and svc == target and w >= onset) else None
            pt = asdict(ServiceMesh.compute_metric_point(svc, active, rps, epoch, ""))
            label_name = category if active else "NORMAL"
            pt.update({
                "run_id": run_id,
                "window": w,
                "fault_type": fault_type or "none",
                "fault_target": target or "",
                "intensity": intensity,
                "label": REV_CLASS_MAPPING[label_name],
                "label_name": label_name,
            })
            rows.append(pt)
    return rows


def generate_experiment_dataset(
    num_runs_per_class: int = 15,
    samples_per_run: int = 20,
    random_seed: int = 42,
    target_services: Optional[Sequence[str]] = None,
    intensity_range: tuple = (0.2, 1.0),
    rps_range: tuple = (5.0, 30.0),
) -> pd.DataFrame:
    """Simulator-sourced dataset of telemetry windows, grouped by ``run_id``.

    ``num_runs_per_class`` healthy runs plus that many runs per simulator fault type
    (7 types; both downstream faults map to DOWNSTREAM_API_FAILURE). Each run has
    ``samples_per_run`` 5-second windows for all six services; faults start after the
    first third. ``target_services`` restricts which services faults are injected on
    (for leave-one-service-out evaluation).
    """
    random.seed(random_seed)  # the simulator draws from the global RNG
    rng = random.Random(random_seed)
    targets = list(target_services or SERVICES)
    onset = max(1, samples_per_run // 3)
    t0 = time.time()
    rows: List[dict] = []

    for r in range(num_runs_per_class):
        rows += _run(f"run-normal-{random_seed}-{r:03d}", None, None, 0.0, samples_per_run, samples_per_run,
                     rng.uniform(*rps_range), t0)
    for fault in SIM_FAULT_TO_CATEGORY:
        for r in range(num_runs_per_class):
            rows += _run(f"run-{fault}-{random_seed}-{r:03d}", fault, rng.choice(targets),
                         round(rng.uniform(*intensity_range), 3), samples_per_run, onset,
                         rng.uniform(*rps_range), t0)
    return pd.DataFrame(rows)


def healthy_points(df: pd.DataFrame) -> List[dict]:
    """All windows that are not under an active fault (for learning baselines)."""
    return df[df["label"] == 0].to_dict(orient="records")
