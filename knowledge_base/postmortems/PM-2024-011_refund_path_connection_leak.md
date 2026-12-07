---
id: PM-2024-011
type: postmortem
title: Connection leak in the order refund path
fault_type: db_pool_exhaustion
services: order-service
severity: P1
---

## Summary
Order-service gradually lost the ability to serve database requests over about six hours, ending in a full outage of order creation. Every request was waiting for a database session that never became free.

## Impact
Order creation failed for 22 minutes at the end of the slow degradation. Refund processing was delayed for four hours.

## Timeline
03:10 a release containing refund retries went out. Through the morning, in-use database sessions crept upward by roughly 15 per hour. 09:20 the pool reached its ceiling and requests started waiting the full acquisition timeout. 09:42 rolling restart restored service.

## Root Cause
A new retry block in the refund handler caught a provider exception and returned early without closing the session it had checked out. Each failed refund leaked one session permanently. Normal traffic did not reveal it in staging because refunds there rarely fail.

## Resolution and Follow-ups
Sessions are now obtained only through a context manager so they are released on every exit path. We added a pool metric for sessions checked out longer than 60 seconds and enabled leak detection logging in the pool in staging.
