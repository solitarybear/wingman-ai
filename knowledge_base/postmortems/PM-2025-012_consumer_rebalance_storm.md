---
id: PM-2025-012
type: postmortem
title: Consumer group rebalance storm delayed order events
fault_type: queue_backlog
services: order-service
severity: P3
---

## Summary
Order event consumers kept leaving and rejoining their consumer group. Each rebalance paused consumption, and lag on the order topic grew for an hour.

## Impact
Order status updates were delayed by up to 25 minutes.

## Timeline
09:15 deploy increased batch processing size. 09:20 consumers begin missing the poll interval and are evicted from the group. 10:05 lag peaks. 10:20 batch size reverted.

## Root Cause
Processing a larger batch took longer than the maximum poll interval, so the broker considered consumers dead and triggered rebalances, during which no partition was consumed.

## Resolution and Follow-ups
Smaller batches, a longer poll interval, cooperative rebalancing, and alerts on rebalance rate and lag.
