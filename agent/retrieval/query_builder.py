"""Turn the agent's observed evidence into retrieval queries.

The previous agent queried the knowledge base with the classifier's label
("DB_POOL_EXHAUSTION order-service"), which only works if the classifier is already
right. Here the query is built from what an on-call engineer would paste into a
search box: the dominant error/warning log lines and a plain description of the
metrics that deviate from the service baseline. No fault label is used.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

_NUM = re.compile(r"\d+(?:\.\d+)?")
_HEX = re.compile(r"\b[0-9a-f]{6,}\b")


def log_template(message: str) -> str:
    """Normalise volatile tokens so repeated occurrences of one error count together."""
    return _NUM.sub("#", _HEX.sub("<id>", message.lower())).strip()


@dataclass
class EvidenceQuery:
    service_id: str
    log_lines: List[str] = field(default_factory=list)
    metric_phrases: List[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Single concatenated query."""
        parts = []
        if self.metric_phrases:
            parts.append(f"{self.service_id}: " + "; ".join(self.metric_phrases))
        parts.extend(self.log_lines)
        return " | ".join(parts) if parts else self.service_id

    @property
    def sub_queries(self) -> List[str]:
        """One query per evidence item, for multi-query retrieval fused with RRF."""
        subs = list(self.log_lines)
        if self.metric_phrases:
            subs.append(f"{self.service_id}: " + "; ".join(self.metric_phrases))
        return subs or [self.service_id]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "service_id": self.service_id,
            "log_lines": self.log_lines,
            "metric_phrases": self.metric_phrases,
            "text": self.text,
            "sub_queries": self.sub_queries,
        }


def describe_metrics(latest: Dict[str, float], baseline: Optional[Dict[str, float]] = None) -> List[str]:
    """Plain-language description of abnormal metrics (thresholds are generic, not per-fault)."""
    if not latest:
        return []
    b = baseline or {}
    phrases: List[str] = []
    cpu = latest.get("cpu_utilization")
    if cpu is not None and cpu >= 85:
        phrases.append(f"cpu utilization {cpu:.0f}%")
    mem = latest.get("memory_utilization")
    if mem is not None and mem >= 85:
        phrases.append(f"memory utilization {mem:.0f}%")
    db = latest.get("db_connections")
    if db is not None and db >= 85:
        phrases.append(f"db connections {db:.0f}/100 in use")
    p95 = latest.get("latency_p95")
    base_p95 = b.get("latency_p95", 100.0)
    if p95 is not None and p95 > max(3 * base_p95, 250):
        phrases.append(f"p95 latency {p95:.0f}ms (baseline {base_p95:.0f}ms)")
    err = latest.get("error_rate")
    if err is not None and err >= 0.05:
        phrases.append(f"error rate {err * 100:.0f}%")
    tout = latest.get("timeout_rate")
    if tout is not None and tout >= 0.05:
        phrases.append(f"timeout rate {tout * 100:.0f}%")
    q = latest.get("queue_depth")
    base_q = b.get("queue", 20.0)
    if q is not None and q > max(10 * base_q, 500):
        phrases.append(f"queue depth {q:.0f} messages")
    return phrases


def build_evidence_query(
    service_id: str,
    logs: List[Dict[str, Any]],
    latest_metrics: Optional[Dict[str, float]] = None,
    baseline: Optional[Dict[str, float]] = None,
    max_log_lines: int = 3,
) -> EvidenceQuery:
    """Pick the most frequent distinct ERROR/WARN templates for the service plus metric phrases."""
    relevant = [
        l for l in logs
        if l.get("service_id") in (None, service_id) and str(l.get("level", "")).upper() in ("ERROR", "WARN")
    ]
    counts: Counter = Counter()
    example: Dict[str, str] = {}
    for l in relevant:
        tpl = log_template(l.get("message", ""))
        if not tpl:
            continue
        counts[tpl] += 1
        example.setdefault(tpl, l["message"])  # logs arrive newest-first; keep the latest raw line
    top = [example[t] for t, _ in counts.most_common(max_log_lines)]
    return EvidenceQuery(
        service_id=service_id,
        log_lines=top,
        metric_phrases=describe_metrics(latest_metrics or {}, baseline),
    )
