---
id: PM-2025-010
type: postmortem
title: Expired provider API credentials rejected all charges
fault_type: downstream_failure
services: payment-service
severity: P1
---

## Summary
The API credential that payment-service uses with the payment provider expired at midnight. The provider rejected every request, which our client surfaced as a generic provider-unavailable error, so responders first assumed a provider outage.

## Impact
Fifty-five minutes without successful card payments overnight; low traffic reduced the count to about 1,200 failures.

## Timeline
00:00 credential expires. 00:01 all charges fail. 00:12 page. 00:35 provider confirms no outage on their side. 00:55 new credential deployed.

## Root Cause
Credentials were rotated annually by hand and the reminder went to a former employee. The client library mapped authentication failures to the same unavailable error as outages, hiding the real reason.

## Resolution and Follow-ups
Credentials moved to the secret manager with automatic rotation, expiry monitoring added, and authentication errors are now logged distinctly.
