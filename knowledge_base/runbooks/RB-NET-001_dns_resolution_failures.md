---
id: RB-NET-001
type: runbook
title: DNS Resolution Failures
fault_type: dns_resolution
services: api-gateway, payment-service
severity: P1
---

## Symptoms
Calls to other services or external hosts fail before a connection is even attempted, with name lookup errors. Failures are intermittent and spread across many services at once, which distinguishes them from a single dependency outage. Latency of successful calls also rises because lookups retry.

## Likely Causes
The cluster DNS pods are overloaded or crash looping; a conntrack table is full so UDP lookups are dropped; ndots settings make every external lookup try several search domains first; or an upstream resolver is failing.

## Diagnosis
Run lookups from an affected pod against the cluster DNS service and directly against an upstream resolver. Check CPU, restarts and error logs of the DNS pods. Count queries per second hitting DNS; an application that resolves names on every request can overwhelm it.

## Remediation
Scale the DNS deployment and enable node-local DNS caching. Use fully qualified names with a trailing dot for external hosts to avoid search-domain expansion, and enable client-side DNS caching in long-lived services.

## Verification
Lookup error counters drop to zero and connection setup latency returns to normal across services.
