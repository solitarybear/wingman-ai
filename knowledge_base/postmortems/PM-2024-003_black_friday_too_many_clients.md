---
id: PM-2024-003
type: postmortem
title: "Black Friday checkout outage: database refused new sessions"
fault_type: db_pool_exhaustion
services: order-service, checkout-service, api-gateway
severity: P1
---

## Summary
For 47 minutes on Black Friday, roughly a third of checkouts failed. Order-service could not open sessions against the primary orders database, and the database itself started rejecting logins with "sorry, too many clients already".

## Impact
About 18,400 checkout attempts failed with HTTP 500. Revenue impact was estimated at 6 percent of the day. Browsing and cart were unaffected.

## Timeline
09:02 traffic reached 3.1x normal. 09:04 order-service autoscaler added 14 replicas. 09:06 first login rejections from the database. 09:11 on-call paged by checkout error-rate alert. 09:31 replicas scaled back and pool size reduced. 09:49 error rate back to baseline.

## Root Cause
Each order-service replica opened a pool of 20 connections. Autoscaling to 24 replicas demanded 480 connections from a server with max_connections set to 400, so the newest replicas could not connect at all and older replicas saturated their pools under the surge. The autoscaler made the problem worse with every replica it added.

## Resolution and Follow-ups
Put PgBouncer in transaction pooling mode in front of the database, cap the autoscaler at a replica count that fits the connection budget, and alert when total configured pool capacity exceeds 80 percent of the server limit.
