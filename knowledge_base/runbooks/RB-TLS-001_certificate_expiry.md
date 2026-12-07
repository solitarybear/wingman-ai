---
id: RB-TLS-001
type: runbook
title: TLS Certificate Expiry
fault_type: tls_certificate
services: api-gateway, payment-service
severity: P1
---

## Symptoms
All connections to one endpoint fail at the handshake at a precise moment, often at midnight UTC, and clients report certificate verification errors. Browsers show a security warning. Internal mutual-TLS calls between services may fail in one direction only.

## Likely Causes
Automated renewal failed silently (for example an ACME challenge could not be served), a certificate was installed manually and forgotten, an intermediate certificate is missing from the chain, or a client trusts an old root bundle.

## Diagnosis
Inspect the served certificate's validity dates and chain with openssl s_client. Check the certificate manager's logs and the status of pending certificate requests. Confirm whether the failing side is the server certificate or a client certificate used for mTLS.

## Remediation
Issue and deploy a new certificate immediately, reload the proxies, and verify the complete chain is served. Add expiry monitoring that alerts 21 days before any certificate expires.

## Verification
Handshakes succeed from external and internal clients and handshake error counters return to zero.
