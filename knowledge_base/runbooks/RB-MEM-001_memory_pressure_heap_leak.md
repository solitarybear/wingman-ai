---
id: RB-MEM-001
type: runbook
title: Memory Pressure and Heap Leak
fault_type: memory_pressure
services: product-service
severity: P2
---

## Symptoms
Resident memory of the process climbs steadily over hours and never comes back down after garbage collection. As the heap fills, collections become frequent and long, so latency becomes spiky: most requests are fine but some stall for seconds during stop-the-world pauses. Eventually allocations fail outright and the runtime throws an out-of-memory error, or the orchestrator kills the container for exceeding its memory limit and it restarts with an empty cache.

## Likely Causes
An unbounded in-memory cache or map that is keyed by something with high cardinality; listeners or callbacks registered per request and never removed; large result sets loaded fully into memory instead of streamed; a heap limit set close to the container limit so native memory pushes the pod over; or a recent change that retains references to request objects.

## Diagnosis
Plot memory after each full collection, not raw usage: if the floor keeps rising, it is a leak. Capture a heap dump or allocation profile from an affected pod and look for the class or structure dominating retained size. Check the restart count and last termination reason of the pods; repeated restarts with the same uptime are a strong signal.

## Remediation
Roll restart the pods (RESTART_SERVICE) to restore service quickly, staggering them so the cache warms gradually. Put a size bound and eviction policy on the offending cache, or revert the change that introduced the retention. If the heap is simply undersized for the working set, increase both the heap and the container limit together and keep headroom for native memory.

## Verification
Post-collection memory should flatten, pause times should fall under 200 ms and the product catalogue p95 should return to around 32 ms. Confirm no new restarts over the next hour.
