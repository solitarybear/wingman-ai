---
id: RB-K8S-001
type: runbook
title: Containers Killed for Memory and Crash Loops
fault_type: memory_pressure
services: product-service, order-service
severity: P2
---

## Symptoms
Pods restart repeatedly and the restart counter climbs. The last state of the container shows it was terminated by the kernel for exceeding its memory limit, with exit code 137, and the pod eventually enters a back-off state between restarts. Capacity drops and the remaining pods take more traffic.

## Likely Causes
The container memory limit is below the real working set; the language runtime's heap is configured without regard to the container limit; native memory (thread stacks, buffers, memory-mapped files) is not counted in the heap; or a leak grows until the limit is hit.

## Diagnosis
Describe the pod and read the last termination reason and exit code. Graph container working-set memory against the limit for the last day. If memory grows linearly until each kill, treat it as a leak and follow RB-MEM-001.

## Remediation
Raise the memory limit and align the runtime heap setting to about 75 percent of it, then restart (RESTART_SERVICE). Fix the leak if one exists. Add memory-based autoscaling only after the per-pod limit is correct.

## Verification
Restart count stops increasing and working-set memory stays below 80 percent of the limit through a traffic peak.
