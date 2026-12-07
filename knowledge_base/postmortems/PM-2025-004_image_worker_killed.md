---
id: PM-2025-004
type: postmortem
title: Image resizing workers repeatedly killed by the kernel
fault_type: memory_pressure
services: product-service
severity: P3
---

## Summary
Product image thumbnails stopped updating because the resizing workers inside product-service were killed by the kernel every few minutes and restarted in a loop.

## Impact
New product images were missing for six hours; no customer-facing errors on existing products.

## Timeline
08:00 a supplier uploaded a batch of very high resolution images. 08:05 workers began restarting with exit code 137. 13:40 memory limit raised and a pixel limit added.

## Root Cause
Decoding a 12,000 by 12,000 pixel image needs over half a gigabyte of native memory outside the managed heap. The container limit covered only the configured heap size plus a small margin.

## Resolution and Follow-ups
Images are downscaled while decoding, input dimensions are capped, and the container limit includes native memory headroom.
