"""Realistic log lines emitted by the simulator while a fault is active.

Each fault has several phrasings of the same underlying problem, the way different
libraries, drivers and proxies would report it in a real system. Some phrasings
appear (in substance) in the knowledge base's error-code references; others use
vocabulary that appears nowhere in the knowledge base. That mismatch is deliberate:
it is what separates lexical from semantic retrieval in the end-to-end evaluation.

Entries are (level, error_type, message).
"""

from __future__ import annotations

import random
from typing import Dict, List, Optional, Tuple

LogTemplate = Tuple[str, str, str]

FAULT_LOG_VARIANTS: Dict[str, List[LogTemplate]] = {
    "db_pool_exhaustion": [
        ("ERROR", "ConnectionPoolTimeoutError",
         "ConnectionPoolTimeoutError: Timeout acquiring PostgreSQL connection after 2500ms (pool exhausted: 100/100 active)"),
        ("ERROR", "OperationalError", "psycopg2.OperationalError: FATAL: sorry, too many clients already"),
        ("ERROR", "TimeoutError",
         "sqlalchemy.exc.TimeoutError: QueuePool limit of size 20 overflow 10 reached, connection timed out, timeout 30.00"),
        ("ERROR", "OperationalError",
         "FATAL: remaining connection slots are reserved for non-replication superuser connections"),
        ("ERROR", "TooManyConnectionsError",
         'asyncpg.exceptions.TooManyConnectionsError: too many connections for role "orders_app"'),
        ("ERROR", "RepositoryError",
         "OrderRepository.create failed: could not obtain a database session within 2.5s (waiters=42)"),
    ],
    "cpu_saturation": [
        ("WARN", "LatencyBudgetExceeded",
         "request handler exceeded latency budget: 1840ms spent on-CPU in signature verification"),
        ("WARN", "CpuThrottling", "cgroup CPU throttling detected: nr_throttled=1834 throttled_time=48.2s in last 60s"),
        ("ERROR", "HeartbeatMissed", "worker heartbeat missed: process 7 unresponsive for 2.1s (run queue length 38)"),
        ("WARN", "HostOverloaded", "load average 15.8 on 4 vCPU; checkout workers starved of processor time"),
        ("ERROR", "LivenessProbeFailed", "liveness probe failed: GET /healthz did not respond within 1s while worker was busy hashing"),
    ],
    "memory_pressure": [
        ("ERROR", "OutOfMemoryError", "OutOfMemoryError: Java heap space exceeded in cache indexer"),
        ("ERROR", "OutOfMemoryError", "java.lang.OutOfMemoryError: GC overhead limit exceeded"),
        ("WARN", "GcPause", "[GC (Allocation Failure) Full GC pause 2.84s, heap 3.9G->3.8G(4.0G)]"),
        ("ERROR", "OOMKilled", "Container product-service terminated: reason=OOMKilled exitCode=137"),
        ("WARN", "HeapPressure", "heap usage at 96% after full collection; old generation not reclaimed"),
        ("ERROR", "MemoryError", "MemoryError: unable to allocate catalog snapshot buffer (requested 512 MiB)"),
    ],
    "downstream_latency": [
        ("ERROR", "ReadTimeout",
         "ReadTimeout: HTTPSConnectionPool(host='api.acquirer-bank.com', port=443): Read timed out. (read timeout=3.5)"),
        ("WARN", "SlowDependency", "acquirer authorization call took 3912ms (SLO 800ms)"),
        ("ERROR", "UpstreamTimeout", "upstream request timeout while calling POST /v2/authorize on acquirer gateway"),
        ("ERROR", "GatewayTimeout", "504 Gateway Timeout from payments-proxy after 3500ms"),
        ("WARN", "OutboundPoolSaturated", "outbound HTTP pool to acquirer: 64/64 connections busy, requests queued"),
        ("ERROR", "DeadlineExceeded", "context deadline exceeded calling acquirer.Authorize"),
    ],
    "downstream_failure": [
        ("ERROR", "PaymentGatewayUnavailableException",
         "PaymentGatewayUnavailableException: 3rd-party acquirer connection refused"),
        ("ERROR", "HTTPError", "HTTP 503 Service Unavailable from https://api.acquirer-bank.com/v2/charges"),
        ("ERROR", "ConnectionRefusedError", "ConnectionRefusedError: [Errno 111] Connection refused (acquirer-gw:443)"),
        ("WARN", "CircuitBreakerOpen", "CircuitBreaker 'acquirer' state changed CLOSED -> OPEN after 50% failure rate"),
        ("ERROR", "UpstreamConnectError",
         "upstream connect error or disconnect/reset before headers. reset reason: connection failure"),
        ("ERROR", "ProviderUnavailable", "charge declined by gateway: provider_unavailable (code=PSP_DOWN)"),
    ],
    "queue_backlog": [
        ("WARN", "ConsumerLag", "consumer lag on topic orders.created partition 3 = 12408 messages"),
        ("WARN", "QueueHighWatermark", "order-ingest queue depth 11872 exceeds high watermark 5000"),
        ("ERROR", "WorkerStall", "worker pool deadlock suspected: 0 of 16 order workers made progress in 60s"),
        ("WARN", "MessageAge", "message age p99 412s on orders.fulfillment queue"),
        ("ERROR", "PublishRejected", "publish rejected: queue 'orders.create' reached x-max-length; message nacked"),
    ],
    "bad_deployment": [
        ("ERROR", "KeyError", "KeyError: 'JWT_SECRET_KEY' configuration missing in release v2.4.1"),
        ("ERROR", "RuntimeError", "RuntimeError: required environment variable JWT_SECRET_KEY is not set"),
        ("ERROR", "InvalidKeyError", "jwt.exceptions.InvalidKeyError: secret key must not be None (build 2.4.1)"),
        ("ERROR", "ValidationError", "settings validation failed for AUTH_ISSUER_URL (field required) in version v2.4.1"),
        ("ERROR", "AttributeError",
         "AttributeError: 'NoneType' object has no attribute 'encode' in token_service.sign (release v2.4.1)"),
    ],
}

# Benign or misleading lines that real services emit regardless of incidents.
BACKGROUND_NOISE: List[LogTemplate] = [
    ("WARN", "SlowRequest", "slow request 412ms GET /products/catalog?page=3"),
    ("WARN", "RetryAttempt", "retrying idempotent GET after connection reset (attempt 1/3)"),
    ("WARN", "DeprecatedHeader", "client sent deprecated header X-Api-Version; please migrate to Accept-Version"),
    ("WARN", "CacheMiss", "cache miss for key product:summary:8812; recomputing"),
    ("INFO", "GcInfo", "young generation collection completed in 18ms"),
]


def sample_fault_log(fault_type: str, rng: Optional[random.Random] = None) -> Optional[LogTemplate]:
    variants = FAULT_LOG_VARIANTS.get(fault_type)
    if not variants:
        return None
    return (rng or random).choice(variants)


def sample_noise_log(rng: Optional[random.Random] = None) -> LogTemplate:
    return (rng or random).choice(BACKGROUND_NOISE)
