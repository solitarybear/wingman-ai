---
id: RB-DISK-001
type: runbook
title: Disk Space Exhaustion
fault_type: disk_pressure
services: order-service
severity: P2
---

## Symptoms
Writes start failing on one node or volume: log lines stop appearing, temporary file creation fails, and databases refuse to write. The orchestrator may evict pods from nodes reporting disk pressure. Errors appear abruptly when the volume reaches 100 percent.

## Likely Causes
Verbose debug logging left enabled, log rotation misconfigured, core dumps or heap dumps accumulating, container images and layers never garbage collected, or a write-ahead log growing because replication or archiving is stuck.

## Diagnosis
Find the largest directories on the affected volume and how quickly usage grows. Check whether usage belongs to logs, images, or database files. For PostgreSQL, check replication slot lag, since an inactive slot retains WAL indefinitely.

## Remediation
Free space safely: rotate and compress logs, delete old dumps, prune unused images, drop inactive replication slots after confirming they are not needed. Then lower the log level and fix rotation. Expand the volume if growth is legitimate.

## Verification
Free space stays above 20 percent and the growth rate is flat; write errors and evictions stop.
