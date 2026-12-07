---
id: PM-2024-007
type: postmortem
title: Checkout slowed to a crawl after password hashing cost increase
fault_type: cpu_saturation
services: checkout-service, api-gateway
severity: P2
---

## Summary
A security hardening change raised the hashing cost used to verify saved payment-method tokens in checkout-service. Each verification became 16 times more expensive and the service ran out of processor time during the evening peak.

## Impact
Checkout p95 latency rose from 70 ms to 2.4 s for 52 minutes and about 3 percent of checkouts timed out at the gateway.

## Timeline
18:05 release shipped. 19:30 traffic peak, pods pinned near 100 percent processor usage and heavily throttled by their CPU limit. 19:52 alert on gateway timeouts. 20:22 cost factor reverted via configuration.

## Root Cause
The cost factor moved from 10 to 14. Verification is pure computation, so each request held a core for about 180 ms. With the configured CPU limit of one core per pod, the scheduler throttled pods for most of every period and requests queued behind each other.

## Resolution and Follow-ups
The verification now runs once per session and the result is cached. Load tests include the hashing path. CPU limits were replaced by requests for latency-sensitive services.
