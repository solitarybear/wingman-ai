---
id: EC-PG-57014
type: error_code
title: "PostgreSQL 57014 query_canceled (statement timeout)"
fault_type: slow_query
services: order-service, product-service
---

## What It Means
"ERROR: canceling statement due to statement timeout" means a query ran longer than statement_timeout and the server cancelled it.

## Common Causes
Missing index causing a sequential scan, stale statistics, lock waits, or an unexpectedly large result set.

## How to Fix
Run EXPLAIN ANALYZE on the query, add the missing index concurrently, or ANALYZE the table. See RB-DB-003.
