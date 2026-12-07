---
id: PM-2024-001
type: postmortem
title: Login outage after user-service release without signing secret
fault_type: bad_deployment
services: user-service, api-gateway
severity: P1
---

## Summary
A user-service release renamed the environment variable holding the token signing secret. The deployment manifest still provided the old name, so the new pods started without a secret and failed every token verification.

## Impact
Nineteen minutes during which 90 percent of logins and authenticated API calls failed.

## Timeline
14:02 rollout of the new version begins. 14:04 error rate climbs as new pods take traffic. 14:09 alert. 14:15 responders notice errors only from new-version pods. 14:21 rollback completes.

## Root Cause
Configuration drift between code and manifest. The application read the secret lazily, so pods passed readiness checks and failed only when handling real requests.

## Resolution and Follow-ups
Settings are validated at startup and the process exits if required secrets are missing; manifests are checked in CI against the application's settings schema; canary analysis gates rollouts on error rate.
