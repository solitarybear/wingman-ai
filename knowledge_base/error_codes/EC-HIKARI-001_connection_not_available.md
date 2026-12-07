---
id: EC-HIKARI-001
type: error_code
title: "HikariCP: Connection is not available, request timed out"
fault_type: db_pool_exhaustion
services: order-service
---

## What It Means
The JDBC pool HikariCP throws SQLTransientConnectionException "HikariPool-1 - Connection is not available, request timed out after 30000ms" when a thread waits longer than connectionTimeout for a pooled connection. The database may be fine; the application's own pool is empty.

## Common Causes
Connections held by slow queries or long transactions, a leak where connections are not closed, or a pool far smaller than the number of concurrent request threads.

## How to Fix
Enable leakDetectionThreshold to log where leaked connections were acquired, shorten transactions, and size the pool to the database's capacity rather than the thread count.
