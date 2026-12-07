---
id: RB-DB-002
type: runbook
title: Database Lock Contention and Long Transactions
fault_type: lock_contention
services: order-service, user-service
severity: P2
---

## Symptoms
A subset of writes becomes very slow or fails with deadlock or lock-timeout errors, typically on a single hot table such as inventory or order status. The database's CPU is modest, but many sessions show a wait event for a lock. Connection usage rises as a side effect because blocked transactions hold their connections.

## Likely Causes
Two code paths update the same rows in different orders and deadlock; a batch job or migration takes a table-level lock during business hours; a transaction stays open while it calls an external service; or an ALTER TABLE waits for an access exclusive lock and queues everyone behind it.

## Diagnosis
Query pg_locks joined with pg_stat_activity to find the blocking process ID and the query it is running. Check whether blockers are application sessions or administrative jobs. Search database logs for deadlock reports, which include both conflicting statements.

## Remediation
Cancel or terminate the blocking session if it is a job or migration. For application deadlocks, make all writers acquire row locks in a consistent order and keep transactions short; never hold a transaction across a network call. Use lock_timeout on migrations so they give up instead of stalling traffic.

## Verification
Lock waits disappear from pg_stat_activity, deadlock reports stop and the hot table's write latency returns to normal. Connection usage falls back as a consequence.
