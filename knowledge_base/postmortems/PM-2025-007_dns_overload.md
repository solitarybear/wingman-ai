---
id: PM-2025-007
type: postmortem
title: Cluster DNS overload caused intermittent lookup failures
fault_type: dns_resolution
services: api-gateway, payment-service, order-service
severity: P1
---

## Summary
A new service resolved the payment provider's hostname on every request with a short-lived resolver. Query volume to cluster DNS tripled, the DNS pods saturated and lookups across all services began timing out.

## Impact
Forty minutes of intermittent failures across many services, roughly 8 percent of requests.

## Timeline
16:00 deploy of the new service. 16:20 DNS pods at their CPU limit. 16:25 scattered failures in several services. 17:00 DNS scaled out and node-local caching enabled.

## Root Cause
No client-side DNS caching and default search-domain expansion multiplied each lookup into five queries.

## Resolution and Follow-ups
Node-local DNS cache, fully qualified external names, and a DNS query rate dashboard.
