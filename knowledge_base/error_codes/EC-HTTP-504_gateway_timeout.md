---
id: EC-HTTP-504
type: error_code
title: "HTTP 504 Gateway Timeout"
fault_type: downstream_latency
services: api-gateway, checkout-service
---

## What It Means
A proxy or gateway did not receive a response from the upstream service within its timeout. Envoy logs "upstream request timeout"; Nginx logs "upstream timed out (110: Connection timed out) while reading response header from upstream".

## Common Causes
The upstream service or one of its dependencies is slow, timeouts in the chain are misaligned, or requests queue in a saturated upstream.

## How to Fix
Find which hop consumes the time using traces, align timeouts so inner timeouts are shorter than outer ones, and protect slow dependencies with circuit breakers. See RB-API-001.
