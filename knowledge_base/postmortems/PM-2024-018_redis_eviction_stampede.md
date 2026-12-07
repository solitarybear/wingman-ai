---
id: PM-2024-018
type: postmortem
title: Cache eviction triggered a stampede on the product database
fault_type: cache_stampede
services: product-service
severity: P2
---

## Summary
The cache cluster used by product-service hit its memory ceiling and began evicting hot keys. Thousands of requests missed simultaneously and all queried the product database for the same items.

## Impact
Thirty minutes of slow product pages and a database CPU alarm.

## Timeline
19:00 new large keys introduced by a feature. 19:40 evictions begin. 19:42 database CPU at 95 percent. 20:10 cache scaled and request coalescing enabled.

## Root Cause
Cache memory was sized for the old key sizes and there was no protection against concurrent recomputation of the same key.

## Resolution and Follow-ups
Request coalescing, expiry jitter, and capacity alerts on cache memory.
