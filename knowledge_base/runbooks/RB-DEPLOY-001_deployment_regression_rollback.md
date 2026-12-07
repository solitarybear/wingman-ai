---
id: RB-DEPLOY-001
type: runbook
title: Deployment Regression and Rollback
fault_type: bad_deployment
services: user-service
severity: P1
---

## Symptoms
Error rate on a service rises sharply within minutes of a new version rolling out, and the errors are new exception types that did not exist before the release. Pods of the new version fail while any remaining pods of the old version keep working, which shows up as a partial error rate during a rolling update. Authentication or startup paths are typical victims because they read configuration first.

## Likely Causes
A required environment variable or secret was renamed, not added to the deployment manifest, or not mounted in the new environment; a dependency upgrade changed behaviour; a database migration and code were shipped in the wrong order; or a default value changed. Configuration problems frequently surface as null or missing-key exceptions at the first place the value is used.

## Diagnosis
Line up the error start time with the deployment history and version labels on failing pods. Diff the environment and secret references between the previous and current manifests. Read the first stack trace after rollout rather than the most frequent one; the first is usually the cause, the rest are consequences.

## Remediation
Roll back to the last known good version (ROLLBACK_DEPLOYMENT) immediately; do not debug forward during an outage. Then fix the manifest or code, add the missing value to the environment, and redeploy behind a canary. Add a startup check that fails fast when required configuration is absent so the next mistake is caught by readiness probes.

## Verification
Error rate returns to baseline within one rollout cycle and the new exception type disappears from logs. Confirm all pods report the previous version label.
