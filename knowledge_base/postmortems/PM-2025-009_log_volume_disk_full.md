---
id: PM-2025-009
type: postmortem
title: Debug logging filled node disks
fault_type: disk_pressure
services: order-service
severity: P2
---

## Summary
Debug logging was enabled on order-service to investigate a bug and never turned off. Logs filled the node disks over a weekend and the nodes started evicting pods.

## Impact
Order-service ran at half capacity for 90 minutes; some writes to the local spool failed.

## Timeline
Friday 17:00 debug level enabled. Sunday 06:10 disk pressure on three nodes. 06:30 pods evicted. 07:40 log level reverted and logs rotated.

## Root Cause
Log level changes had no expiry and the log rotation size limit was missing for the container runtime.

## Resolution and Follow-ups
Temporary log levels now expire after four hours and the runtime rotates container logs at 100 MB.
