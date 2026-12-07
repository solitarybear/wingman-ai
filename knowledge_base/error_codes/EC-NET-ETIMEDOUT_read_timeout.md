---
id: EC-NET-ETIMEDOUT
type: error_code
title: "Read timeouts and ETIMEDOUT"
fault_type: downstream_latency
services: payment-service
---

## What It Means
"ReadTimeout: Read timed out", "ETIMEDOUT", "context deadline exceeded" and "SocketTimeoutException: Read timed out" mean a connection was established but the response did not arrive before the client's timeout.

## Common Causes
A slow dependency, network packet loss, or a timeout set shorter than the dependency's normal latency.

## How to Fix
Check the dependency's latency and status, use per-call timeouts with a total deadline, and add hedging or fallback. See RB-API-001.
