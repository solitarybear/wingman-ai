---
id: RB-RATE-001
type: runbook
title: Upstream Rate Limiting
fault_type: rate_limiting
services: payment-service, api-gateway
severity: P3
---

## Symptoms
A dependency answers a portion of requests with too-many-requests responses, frequently with a Retry-After header. Failures follow a sawtooth: they start when traffic crosses a threshold and stop at the beginning of each quota window.

## Likely Causes
Organic growth or a promotion pushed traffic above the provider's quota; a batch job shares the same API key as live traffic; client retries without backoff multiply the request rate; or the provider lowered our limit.

## Diagnosis
Plot outbound request rate per API key against the documented quota. Check whether rejected requests are retries. Inspect response headers that expose remaining quota.

## Remediation
Honour Retry-After with exponential backoff and jitter, move batch work to a separate key or off-peak schedule, cache responses that do not change, and request a quota increase. Throttle low-priority traffic at our edge (THROTTLE_TRAFFIC).

## Verification
Too-many-requests responses fall to near zero and outbound rate stays under 80 percent of quota.
