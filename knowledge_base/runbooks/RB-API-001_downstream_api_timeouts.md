---
id: RB-API-001
type: runbook
title: Downstream API Latency and Timeouts
fault_type: downstream_latency
services: payment-service, checkout-service
severity: P2
---

## Symptoms
The service's own resources look healthy (processor, memory and database are normal) yet its latency climbs to several seconds and a growing share of requests end in timeouts. Distributed traces show the time is spent inside the outbound call to a third party, such as the card acquirer used by payment-service. Callers further up see gateway timeouts rather than explicit errors.

## Likely Causes
The external provider is degraded but not down: maintenance windows, regional problems or their own capacity issues make responses slow. Our client timeouts may be longer than our callers' timeouts, so work continues after the caller has given up. Outbound connection pools or worker threads fill up while waiting on slow responses, which turns a partial slowdown into a full one.

## Diagnosis
Split latency in traces into local time and time spent in the outbound span; if almost all of it is in the outbound span, the dependency is the cause. Check the provider's status page and compare latency per provider region or endpoint. Look at the outbound HTTP connection pool: busy connections at the maximum together with queued requests means we are waiting on them, not overloading them.

## Remediation
Shorten the outbound timeout so it is below the caller's budget, enable or tighten the circuit breaker so slow calls fail fast, and route to a secondary provider if one is configured. Throttle non-critical traffic (THROTTLE_TRAFFIC) to protect threads for payment authorisation. Do not restart the service; it is not the cause and restarts drop in-flight payments.

## Verification
Outbound span duration returns under the 800 ms SLO, timeout rate falls to zero and checkout success rate recovers. Leave the circuit breaker in its normal configuration once the provider confirms recovery.
