---
id: RB-CFG-001
type: runbook
title: Runtime Configuration and Feature Flag Changes
fault_type: config_change
services: checkout-service, user-service
severity: P2
---

## Symptoms
Behaviour changes in production without any deploy: a new error appears, a percentage of users hit a different code path, or a limit changes. Deployment history is quiet, which sends responders in the wrong direction.

## Likely Causes
A feature flag was turned on for more users than intended, a remote configuration value was edited by hand, a configuration service pushed a malformed document, or an experiment reached a cohort the code was not ready for.

## Diagnosis
Check the audit log of the flag and configuration systems for changes near the start time. Compare the configuration snapshot served to failing and healthy instances.

## Remediation
Revert the flag or configuration value through the configuration system, which is faster than a code rollback. Add validation and staged rollout to configuration changes, the same as code.

## Verification
The error disappears within one configuration refresh interval and the audit log shows the reverted value.
