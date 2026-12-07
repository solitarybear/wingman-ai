---
id: EC-NET-ECONNREFUSED
type: error_code
title: "ECONNREFUSED / ECONNRESET connection errors"
fault_type: downstream_failure
services: payment-service, checkout-service
---

## What It Means
"connect ECONNREFUSED", "ConnectionRefusedError: [Errno 111] Connection refused" or "Connection reset by peer" mean the remote host actively rejected or dropped the TCP connection. Nothing is listening on the port, a firewall rejects it, or the remote process crashed.

## Common Causes
Dependency down or restarting, wrong host or port after a configuration change, a load balancer with no healthy targets, or an exhausted listen backlog on the remote side.

## How to Fix
Confirm the dependency is up from the client's network location, check recent configuration changes to its address, and fail fast with a circuit breaker while it is down. See RB-PAY-002.
