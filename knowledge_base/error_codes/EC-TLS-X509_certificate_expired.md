---
id: EC-TLS-X509
type: error_code
title: "TLS errors: x509 certificate has expired"
fault_type: tls_certificate
services: api-gateway, payment-service
---

## What It Means
"x509: certificate has expired or is not yet valid", "SSL: CERTIFICATE_VERIFY_FAILED" and "PKIX path building failed" mean the peer's certificate failed validation during the handshake.

## Common Causes
Expired certificate, missing intermediate, wrong system time, or an outdated trust store.

## How to Fix
Inspect the served chain and validity dates, renew and redeploy, and check host clocks. See RB-TLS-001.
