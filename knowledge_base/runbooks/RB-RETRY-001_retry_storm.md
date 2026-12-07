---
id: RB-RETRY-001
type: runbook
title: Retry Storms and Thundering Herds
fault_type: retry_storm
services: checkout-service, payment-service, api-gateway
severity: P2
---

## Symptoms
A small dependency failure turns into a large one: request volume to the dependency multiplies to several times normal traffic even though user traffic is flat, and the dependency never gets a chance to recover. Each layer of the call chain shows its own retries.

## Likely Causes
Retries configured at several layers multiply (three layers of three retries is twenty-seven calls), retries happen immediately without backoff, clients reconnect simultaneously after an outage, or timeouts are shorter than the dependency's normal latency so healthy calls are retried.

## Diagnosis
Compare inbound user request rate with outbound call rate per dependency; the ratio exposes the amplification. Inspect retry policies in gateway, service and client library configuration.

## Remediation
Disable retries at all but one layer, add exponential backoff with jitter and a retry budget, and enable circuit breakers. Temporarily throttle traffic (THROTTLE_TRAFFIC) to let the dependency recover.

## Verification
The outbound-to-inbound ratio returns close to one and the dependency's error rate falls.
