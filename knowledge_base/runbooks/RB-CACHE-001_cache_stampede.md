---
id: RB-CACHE-001
type: runbook
title: Cache Stampede and Eviction Storms
fault_type: cache_stampede
services: product-service
severity: P2
---

## Symptoms
Cache hit ratio falls suddenly and the backing database receives a burst of identical queries for the same popular keys. Latency rises for read-heavy endpoints such as the product catalogue, and the database's CPU spikes even though traffic is unchanged.

## Likely Causes
Many hot keys expire at the same moment because they were written with an identical time-to-live; the cache cluster evicted keys under memory pressure; a cache node restarted and came back empty; or a deploy changed the key format so every lookup misses.

## Diagnosis
Compare cache hit ratio, evictions and expirations around the start time. Check whether misses concentrate on a small number of keys. Look at the cache cluster's memory usage and maxmemory policy.

## Remediation
Enable request coalescing so only one caller recomputes a missing key, add random jitter to expiry times, and pre-warm the most popular keys. If the cache is evicting, scale its memory. Rate limit cache-miss recomputation to protect the database.

## Verification
Hit ratio returns above 95 percent and database read QPS falls back to baseline.
