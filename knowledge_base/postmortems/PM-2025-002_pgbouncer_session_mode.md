---
id: PM-2025-002
type: postmortem
title: Proxy pooler accidentally switched to session mode
fault_type: db_pool_exhaustion
services: order-service, user-service
severity: P2
---

## Summary
After an infrastructure change, the connection proxy in front of PostgreSQL ran in session pooling mode instead of transaction mode. Every client connection pinned a server connection for its lifetime, so the server-side pool ran dry during the afternoon peak.

## Impact
Thirty-five minutes of intermittent failures on order and user endpoints; roughly 4 percent of requests failed.

## Timeline
14:00 Terraform change to the proxy configuration applied. 16:30 peak traffic begins. 16:41 clients start waiting for a server connection in the proxy. 17:05 configuration reverted, waiters cleared within a minute.

## Root Cause
A refactor of the proxy's configuration template dropped the pool_mode setting, and the default is session mode. Client applications hold idle connections in their own pools, so in session mode they reserved every server connection even when idle.

## Resolution and Follow-ups
Set pool_mode explicitly, added a configuration test asserting transaction mode, and added an alert on the proxy's client wait count.
