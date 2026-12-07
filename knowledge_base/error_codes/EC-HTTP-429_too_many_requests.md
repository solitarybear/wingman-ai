---
id: EC-HTTP-429
type: error_code
title: "HTTP 429 Too Many Requests"
fault_type: rate_limiting
services: payment-service, api-gateway
---

## What It Means
The server is rate limiting the client. Responses often include Retry-After and quota headers such as X-RateLimit-Remaining.

## Common Causes
Traffic above the agreed quota, shared API keys, or retries without backoff.

## How to Fix
Honour Retry-After, add exponential backoff with jitter, and separate batch traffic. See RB-RATE-001.
