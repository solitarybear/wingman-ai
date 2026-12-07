---
id: PM-2025-003
type: postmortem
title: Code shipped before its schema migration
fault_type: bad_deployment
services: user-service
severity: P2
---

## Summary
A new version of user-service queried a column that a pending migration was supposed to add. The migration job failed silently, so every profile request failed after the rollout.

## Impact
Twenty-six minutes of failed profile reads and updates.

## Timeline
10:30 deploy pipeline runs migration job (fails on a lock timeout) and then the application rollout. 10:33 errors begin. 10:50 responders identify the missing column. 10:56 rollback.

## Root Cause
The pipeline did not stop the rollout when the migration job failed, and the code was not backward compatible with the old schema.

## Resolution and Follow-ups
Pipelines now gate rollout on migration success, and schema changes follow expand-then-contract so code works with both versions.
