---
id: PM-2024-009
type: postmortem
title: Product catalogue cache grew without bound
fault_type: memory_pressure
services: product-service, api-gateway
severity: P2
---

## Summary
Product-service kept a local cache of rendered catalogue pages keyed by the full query string, including tracking parameters. The cache never evicted, the heap filled over two days, and the service spent most of its time in garbage collection.

## Impact
Product page latency became erratic for about three hours, with some requests taking over four seconds, and two pods were killed by the orchestrator.

## Timeline
Day 1 09:00 marketing campaign with unique tracking parameters starts. Day 2 21:10 first long collection pauses. Day 2 22:40 pods restarted by the orchestrator. Day 3 00:15 cache key normalised and size bound deployed.

## Root Cause
Unique tracking parameters made nearly every request a new cache entry. Without a maximum size the cache retained millions of rendered pages. Post-collection heap usage rose steadily, a classic leak pattern.

## Resolution and Follow-ups
Strip tracking parameters from cache keys, cap the cache at 50,000 entries with LRU eviction, and alert when post-collection heap exceeds 80 percent.
