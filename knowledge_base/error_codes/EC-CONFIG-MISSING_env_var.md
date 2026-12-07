---
id: EC-CONFIG-MISSING
type: error_code
title: "Missing configuration: KeyError and unset environment variables"
fault_type: bad_deployment
services: user-service
---

## What It Means
"KeyError: 'SOME_SETTING'", "RuntimeError: required environment variable is not set", "ValidationError: field required" from a settings class, or "NoneType object has no attribute" at the first use of a setting all indicate the process started without a configuration value it needs.

## Common Causes
A variable renamed in code but not in the deployment manifest, a secret not mounted in the new environment, or a typo in the manifest.

## How to Fix
Roll back the release, compare the manifest with the previous version, and validate required settings at startup so the pod fails readiness instead of serving errors. See RB-DEPLOY-001.
