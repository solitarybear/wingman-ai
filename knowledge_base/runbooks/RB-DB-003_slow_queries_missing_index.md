---
id: RB-DB-003
type: runbook
title: Slow Queries and Missing Indexes
fault_type: slow_query
services: order-service, product-service
severity: P3
---

## Symptoms
Specific endpoints become slow while others stay fast, and the database host's CPU and disk read throughput rise. Statement timeouts start cancelling queries. The problem often appears gradually as a table grows, or suddenly after a deploy introduces a new query shape.

## Likely Causes
A query lacks a suitable index and performs a sequential scan; table statistics are stale so the planner picks a bad plan; an ORM change generated an N+1 pattern; or a query filters on a function of a column that defeats the index.

## Diagnosis
Use pg_stat_statements to rank queries by total time and mean time. Run EXPLAIN (ANALYZE, BUFFERS) on the top offender and look for sequential scans on large tables and row estimate errors. Compare with the plan before the last deploy if available.

## Remediation
Create the missing index concurrently so writes are not blocked, run ANALYZE on the table, or roll back the change that introduced the query. Add a statement timeout for the endpoint so a slow query cannot occupy a connection indefinitely.

## Verification
The query's mean time in pg_stat_statements drops, statement timeouts stop and the endpoint's p95 returns to baseline.
