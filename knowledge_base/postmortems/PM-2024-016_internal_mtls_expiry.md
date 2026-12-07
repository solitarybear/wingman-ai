---
id: PM-2024-016
type: postmortem
title: Internal mutual TLS certificate expired
fault_type: tls_certificate
services: api-gateway, payment-service
severity: P1
---

## Summary
The client certificate that api-gateway presents to payment-service expired. Payment-service rejected the handshake, so all payment calls failed although both services were healthy.

## Impact
Twenty-two minutes of failed payments.

## Timeline
00:00 certificate expires. 00:02 alerts on payment failures. 00:14 handshake errors spotted in gateway logs. 00:22 new certificate issued and gateway reloaded.

## Root Cause
The certificate was issued manually two years earlier outside the certificate manager and had no expiry monitoring.

## Resolution and Follow-ups
All internal certificates are issued by the certificate manager with 30-day lifetimes and automatic rotation.
