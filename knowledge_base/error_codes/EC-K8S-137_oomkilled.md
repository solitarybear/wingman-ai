---
id: EC-K8S-137
type: error_code
title: "Kubernetes OOMKilled, exit code 137"
fault_type: memory_pressure
services: product-service, order-service
---

## What It Means
A container with lastState terminated reason "OOMKilled" and exitCode 137 was killed with SIGKILL by the kernel's out-of-memory killer because it exceeded its memory limit. Repeated kills lead to CrashLoopBackOff.

## Common Causes
Memory limit lower than the real working set, native memory not accounted for, or a memory leak.

## How to Fix
Inspect container_memory_working_set_bytes against the limit, raise the limit or fix the leak. See RB-K8S-001.
