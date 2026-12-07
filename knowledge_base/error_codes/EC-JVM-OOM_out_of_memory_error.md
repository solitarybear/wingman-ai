---
id: EC-JVM-OOM
type: error_code
title: "java.lang.OutOfMemoryError variants"
fault_type: memory_pressure
services: product-service
---

## What It Means
"java.lang.OutOfMemoryError: Java heap space" means an allocation failed because the heap is full. "GC overhead limit exceeded" means the JVM spent over 98 percent of time collecting garbage while recovering under 2 percent of the heap. "Metaspace" means class metadata space is full.

## Common Causes
A leak retaining objects, an unbounded cache, loading a huge result set into memory, or a heap configured too small for the working set.

## How to Fix
Capture a heap dump with -XX:+HeapDumpOnOutOfMemoryError, find the dominant retained objects, bound caches, and size -Xmx to about 75 percent of the container limit. See RB-MEM-001.
