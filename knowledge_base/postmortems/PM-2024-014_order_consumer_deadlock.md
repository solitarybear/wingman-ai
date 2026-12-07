---
id: PM-2024-014
type: postmortem
title: Order consumers deadlocked and fulfilment stalled
fault_type: queue_backlog
services: order-service, checkout-service
severity: P3
---

## Summary
Orders were accepted but sat unprocessed for 70 minutes. The workers that consume new orders from the queue all blocked on the same lock and stopped acknowledging messages, so the backlog grew past ten thousand orders.

## Impact
No orders were lost, but confirmation emails and warehouse picking were delayed by up to 70 minutes and customer support volume tripled.

## Timeline
12:05 a release introduced a shared inventory lock. 12:30 lunchtime peak. 12:34 acknowledgement rate falls to zero. 13:20 support reports missing confirmations. 13:28 thread dump shows all workers waiting on the inventory lock. 13:44 workers restarted with the lock removed; backlog drained by 14:15.

## Root Cause
Two code paths acquired the inventory lock and the order row lock in opposite orders. Under concurrency the workers deadlocked each other. Monitoring tracked API latency, which stayed normal, but not message age.

## Resolution and Follow-ups
Consistent lock ordering, alerting on oldest-message age above 120 seconds, and a fulfilment latency SLO.
