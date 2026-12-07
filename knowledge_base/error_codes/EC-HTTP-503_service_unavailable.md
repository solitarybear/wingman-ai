---
id: EC-HTTP-503
type: error_code
title: "HTTP 503 Service Unavailable"
fault_type: downstream_failure
services: payment-service, api-gateway
---

## What It Means
The server, or a proxy in front of it, cannot handle the request right now. From an external provider it usually means an outage, maintenance or load shedding. Envoy reports "no healthy upstream" or "upstream connect error or disconnect/reset before headers" with status 503.

## Common Causes
Provider outage, all upstream instances failing health checks, overload protection, or maintenance mode.

## How to Fix
Fail fast with a circuit breaker, fail over to an alternate provider, and retry later with backoff. See RB-PAY-002.
