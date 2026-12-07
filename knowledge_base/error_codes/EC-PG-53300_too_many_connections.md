---
id: EC-PG-53300
type: error_code
title: "PostgreSQL 53300 too_many_connections"
fault_type: db_pool_exhaustion
services: order-service, user-service
---

## What It Means
SQLSTATE 53300 is raised when a new session is refused because the server reached max_connections. Typical messages are "FATAL: sorry, too many clients already" and "FATAL: remaining connection slots are reserved for non-replication superuser connections". Drivers wrap it, for example psycopg2.OperationalError or asyncpg TooManyConnectionsError.

## Common Causes
Sum of application pool sizes across all replicas exceeds max_connections, autoscaling added replicas, connections leaked by the application, or many sessions idle in transaction.

## How to Fix
Reduce per-replica pool size or put a transaction-mode pooler in front of the database; terminate idle-in-transaction sessions; see RB-DB-001 for the full procedure.
