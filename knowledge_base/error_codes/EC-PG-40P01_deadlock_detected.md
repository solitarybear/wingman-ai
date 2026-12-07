---
id: EC-PG-40P01
type: error_code
title: "PostgreSQL 40P01 deadlock_detected"
fault_type: lock_contention
services: order-service
---

## What It Means
"ERROR: deadlock detected" with DETAIL "Process 123 waits for ShareLock on transaction 456; blocked by process 789" means two transactions waited on each other's locks and the server aborted one of them.

## Common Causes
Rows updated in different orders by different code paths, or long transactions that lock many rows.

## How to Fix
Acquire locks in a consistent order, keep transactions short, and retry the aborted transaction. See RB-DB-002.
