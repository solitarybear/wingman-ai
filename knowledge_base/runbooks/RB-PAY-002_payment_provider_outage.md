---
id: RB-PAY-002
type: runbook
title: Payment Provider Outage and Circuit Breaking
fault_type: downstream_failure
services: payment-service, checkout-service
severity: P1
---

## Symptoms
Payment authorisations fail quickly rather than slowly: the acquirer or payment service provider refuses connections or answers with service-unavailable responses, so payment-service returns errors within milliseconds. Checkout reports bad-gateway responses for every order that needs a card charge, while browsing, login and cart operations are unaffected.

## Likely Causes
The provider is having an outage or is in an unannounced maintenance window; our credentials or IP allow-list entry with the provider expired; a network path to the provider (NAT gateway, egress proxy) failed; or the provider is shedding our traffic after we exceeded a contractual rate.

## Diagnosis
Distinguish refusal from slowness: errors that arrive in a few milliseconds mean the provider or the network path is rejecting us, whereas multi-second failures point to latency (see RB-API-001). Test the provider endpoint from a pod and from outside the cluster to locate the break. Check whether all merchants or only one merchant account fail, which separates a provider outage from a credential problem.

## Remediation
Open the circuit breaker for the failing provider so checkout fails fast with a clear message instead of tying up threads. Fail over to the secondary acquirer if contracted. Queue non-urgent captures for later retry with idempotency keys so nothing is charged twice. Contact the provider's support with request IDs. Restarting payment-service will not help.

## Verification
Once the provider recovers, close the breaker gradually using half-open probing and watch authorisation success rate return above 98 percent. Replay queued captures and reconcile them against the provider's settlement report.
