---
id: PM-2025-011
type: postmortem
title: Retries amplified a partial payment outage
fault_type: retry_storm
services: checkout-service, payment-service, api-gateway
severity: P2
---

## Summary
A brief partial failure in payment-service was multiplied by retries at the gateway, checkout and client library layers. Payment-service received nine times its normal traffic and could not recover until retries were disabled.

## Impact
Fifty minutes of degraded checkout instead of the two minutes the original fault would have caused.

## Timeline
12:00 two payment pods restart. 12:01 retries begin at three layers. 12:05 payment-service overloaded. 12:45 gateway retries disabled. 12:50 recovery.

## Root Cause
Uncoordinated retry policies with no backoff or retry budget.

## Resolution and Follow-ups
Retries allowed only at the client library with exponential backoff, jitter and a 10 percent retry budget.
