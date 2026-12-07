---
id: PM-2025-006
type: postmortem
title: Catastrophic regular expression backtracking in address validation
fault_type: cpu_saturation
services: checkout-service
severity: P2
---

## Summary
A single malformed shipping address sent checkout-service workers into an expensive regular expression evaluation that took seconds per request. A bot retried the same request, keeping every worker busy computing.

## Impact
Twenty-eight minutes of elevated latency across all checkout endpoints, including those unrelated to address validation.

## Timeline
11:14 bot traffic begins. 11:16 processor usage on all checkout pods jumps to 99 percent. 11:30 profile captured showing a regex engine frame consuming most samples. 11:42 offending pattern replaced by hotfix.

## Root Cause
The validation pattern contained nested quantifiers that backtrack exponentially on long inputs that almost match. Inputs were not length-limited before validation.

## Resolution and Follow-ups
Replaced the pattern with a linear-time parser, limited input length, and added a fuzzing test for validation patterns.
