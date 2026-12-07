---
id: PM-2024-012
type: postmortem
title: Card acquirer maintenance window slowed every payment
fault_type: downstream_latency
services: payment-service, checkout-service, api-gateway
severity: P2
---

## Summary
Our primary card acquirer performed database maintenance during European business hours. Their authorisation API stayed up but answered in three to five seconds instead of 300 milliseconds, and our payment flow became slow enough that the gateway gave up on many checkouts.

## Impact
For 64 minutes checkout conversion fell by 21 percent and 9 percent of checkout requests ended in gateway timeouts.

## Timeline
10:00 provider maintenance begins (announced only in a partner newsletter). 10:03 payment-service outbound span duration jumps. 10:09 alert on checkout latency. 10:25 responders confirm our own pods are healthy. 10:40 traffic shifted to the secondary acquirer. 11:04 provider maintenance ends.

## Root Cause
External dependency slowness. Our outbound timeout to the acquirer was 10 seconds while the gateway's budget for the whole checkout was 5 seconds, so payment-service kept waiting on calls whose callers had already left, and its outbound connection pool filled with slow requests.

## Resolution and Follow-ups
Outbound timeout reduced to 3.5 seconds, latency-based routing to the secondary acquirer added, and we subscribed to the provider's machine-readable status feed.
