---
id: EC-SQLA-QUEUEPOOL
type: error_code
title: "SQLAlchemy QueuePool limit reached"
fault_type: db_pool_exhaustion
services: order-service, user-service
---

## What It Means
sqlalchemy.exc.TimeoutError "QueuePool limit of size 5 overflow 10 reached, connection timed out, timeout 30" means every pooled and overflow connection was checked out and the caller waited pool_timeout seconds without getting one.

## Common Causes
Sessions not closed (missing context manager or scoped session cleanup), background tasks sharing the request pool, or concurrency higher than pool_size plus max_overflow.

## How to Fix
Always close sessions, set pool_pre_ping and pool_recycle, size pool_size and max_overflow against the database limit, and see RB-DB-001.
