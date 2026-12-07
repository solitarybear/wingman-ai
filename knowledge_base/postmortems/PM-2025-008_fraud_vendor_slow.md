---
id: PM-2025-008
type: postmortem
title: Slow fraud-scoring vendor tied up payment threads
fault_type: downstream_latency
services: payment-service
severity: P2
---

## Summary
The fraud-scoring vendor that payment-service calls before authorisation started taking several seconds per request. Because the call was synchronous on a fixed worker pool, payment-service's workers spent their time waiting and new payments queued.

## Impact
Forty minutes of slow payments; 5 percent of payment attempts timed out.

## Timeline
15:20 vendor latency rises. 15:24 payment-service p95 exceeds 3 seconds. 15:35 traces show 90 percent of time in the fraud-scoring span. 16:00 fallback to rules-only scoring enabled.

## Root Cause
Vendor degradation combined with no timeout budget on the scoring call and no fallback path.

## Resolution and Follow-ups
Scoring call limited to 400 ms with a rules-based fallback, and the call moved to an asynchronous client so slowness no longer consumes workers.
