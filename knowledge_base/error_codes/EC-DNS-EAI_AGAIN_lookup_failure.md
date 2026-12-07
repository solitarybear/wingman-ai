---
id: EC-DNS-EAI_AGAIN
type: error_code
title: "DNS lookup failures: EAI_AGAIN, ENOTFOUND, NXDOMAIN"
fault_type: dns_resolution
services: api-gateway, payment-service
---

## What It Means
"getaddrinfo EAI_AGAIN host" is a temporary resolver failure; "ENOTFOUND" and "NXDOMAIN" mean the name does not exist; "Temporary failure in name resolution" is the glibc wording.

## Common Causes
Overloaded or crashing cluster DNS, upstream resolver issues, typos in hostnames, or search-domain expansion.

## How to Fix
Check DNS pod health and query rate, enable caching, and use fully qualified names. See RB-NET-001.
