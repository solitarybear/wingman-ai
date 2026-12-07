"""Reproducible simulated incidents for end-to-end retrieval / diagnosis evaluation.

One trial = clear telemetry -> inject a fault -> drive synthetic traffic through the
service mesh -> sample metrics -> collect the evidence exactly the way the agent's
diagnostic tools do -> build the evidence query. The injected fault type is the
ground-truth root cause; nothing about it is passed to the query.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any, Dict, List

from agent.retrieval.query_builder import EvidenceQuery, build_evidence_query
from agent.tools.diagnostic_tools import diagnostic_tools
from simulator.faults.fault_engine import fault_engine
from simulator.services.mesh import ServiceMesh, service_mesh
from simulator.telemetry.buffer import telemetry_buffer

SIMULATED_FAULTS = [
    "db_pool_exhaustion",
    "cpu_saturation",
    "memory_pressure",
    "downstream_latency",
    "downstream_failure",
    "queue_backlog",
    "bad_deployment",
]


@dataclass
class SimulatedIncident:
    fault_type: str
    service_id: str
    seed: int
    intensity: float
    evidence: EvidenceQuery
    log_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fault_type": self.fault_type,
            "service_id": self.service_id,
            "seed": self.seed,
            "intensity": self.intensity,
            "log_count": self.log_count,
            "evidence": self.evidence.to_dict(),
        }


async def _drive(n_requests: int) -> None:
    for _ in range(n_requests):
        await service_mesh._execute_synthetic_request()


def simulate_incident(fault_type: str, seed: int, n_requests: int = 120) -> SimulatedIncident:
    """Run one seeded fault trial and return the evidence the agent would see."""
    random.seed(seed)  # the simulator draws from the global RNG
    rng = random.Random(seed)
    intensity = round(rng.uniform(0.5, 1.0), 2)

    fault_engine.stop_all_faults()
    telemetry_buffer.clear()
    fault = fault_engine.inject_fault(fault_type, intensity=intensity, duration_seconds=600)
    try:
        asyncio.run(_drive(n_requests))
        service_mesh.sample_metrics_now()
        svc = fault.target_service_id
        logs: List[Dict[str, Any]] = diagnostic_tools.search_logs(service_id=svc, limit=60)["logs"]
        metrics = diagnostic_tools.get_service_metrics(svc, limit=5).get("latest_summary", {})
        baseline = ServiceMesh.SERVICE_BASELINES.get(svc, {})
        evidence = build_evidence_query(svc, logs, metrics, baseline)
        return SimulatedIncident(fault_type, svc, seed, intensity, evidence, len(logs))
    finally:
        fault_engine.stop_all_faults()
