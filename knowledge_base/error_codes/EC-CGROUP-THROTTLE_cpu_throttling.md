---
id: EC-CGROUP-THROTTLE
type: error_code
title: "cgroup CPU throttling (nr_throttled, throttled_time)"
fault_type: cpu_saturation
services: checkout-service
---

## What It Means
The cgroup statistics nr_throttled and throttled_time (exposed as container_cpu_cfs_throttled_periods_total) count scheduler periods in which the container used its full CPU quota and was paused until the next period.

## Common Causes
A CPU limit set close to normal usage, a burst of compute-heavy requests, or a code regression that increased processor time per request.

## How to Fix
Profile for hot code paths, raise or remove the CPU limit for latency-sensitive services, and scale out. See RB-CPU-001.
