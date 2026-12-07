---
id: PM-2024-005
type: postmortem
title: Payment service provider regional outage
fault_type: downstream_failure
services: payment-service, checkout-service, api-gateway
severity: P1
---

## Summary
Our payment service provider lost its EU region. Every authorisation request was rejected instantly: connections were refused or answered with service-unavailable. Checkout failed for all card payments until we failed over.

## Impact
Thirty-one minutes during which no card payment succeeded; about 7,900 failed checkouts.

## Timeline
13:12 first refusals. 13:13 payment error rate reaches 85 percent. 13:15 alert fires. 13:20 provider status page confirms outage. 13:43 failover to secondary provider completed.

## Root Cause
Third-party outage. Our side behaved correctly but failover to the secondary provider was manual and took 23 minutes because the runbook was out of date.

## Resolution and Follow-ups
Automated failover triggered by the circuit breaker opening for more than two minutes, and quarterly failover drills.
