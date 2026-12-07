---
id: RB-CPU-001
type: runbook
title: CPU Saturation and Compute Starvation
fault_type: cpu_saturation
services: checkout-service
severity: P2
---

## Symptoms
Every endpoint of the service slows down at once, not just the ones that call a dependency. Processor utilisation on the pods sits above 95 percent and the container runtime reports heavy throttling. Latency grows with load in a straight line, error rates stay relatively low at first, and then health checks begin to fail because the process cannot answer them in time, which causes restarts that make the remaining pods even busier.

## Likely Causes
A code path became much more expensive: a hashing or signature cost factor was raised, a regular expression backtracks catastrophically on certain input, a loop runs over a list that grew by orders of magnitude, or serialisation of a large payload happens on every request. It can also be a container CPU limit that is too low for normal traffic, so the kernel's completely fair scheduler throttles the process every period.

## Diagnosis
Confirm it is compute and not waiting: high CPU with low I/O wait and few blocked threads means work is being done, not awaited. Take a CPU profile or flame graph from one pod for 30 seconds and look for the single hot frame. Check cgroup statistics for throttled periods. Correlate the start time with deployments and feature-flag changes, since most CPU regressions are introduced by a change.

## Remediation
Scale out horizontally to buy time, then remove the cause: roll back the change that introduced the hot path, or disable the feature flag. If the limit is simply too low, raise the CPU limit or remove it and keep only a request. Restarting pods (RESTART_SERVICE) helps only if the expensive work is a stuck background job.

## Verification
Processor utilisation should return below 60 percent, throttled periods should drop to near zero and p95 latency should fall back to the baseline of roughly 65 ms for checkout. Watch for one traffic peak before closing.
