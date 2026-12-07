---
id: RB-DB-001
type: runbook
title: Database Connection Pool Exhaustion
fault_type: db_pool_exhaustion
services: order-service, checkout-service
severity: P1
---

## Symptoms
Requests that touch the orders database start failing while requests that do not touch it stay healthy. The service's database connection gauge sits flat at the configured ceiling (for order-service that is 100 of 100) and stays there instead of oscillating. Latency on write endpoints jumps from tens of milliseconds to several seconds because callers wait for a free connection before timing out. Upstream, checkout-service and api-gateway report HTTP 500s that look like their own failures but trace back to order-service.

## Likely Causes
The pool is a fixed-size resource, so exhaustion always means connections are being held longer than expected or requested faster than they are released. Common reasons: a connection leak where an exception path never returns the connection, long transactions left idle in transaction, a traffic burst larger than the pool was sized for, slow queries (often a missing index) that hold each connection for seconds, or more application replicas than the database's max_connections budget allows.

## Diagnosis
Compare the pool gauge with request rate: if connections are pinned at the maximum while traffic is normal, suspect a leak or slow queries rather than load. Look at the database side with pg_stat_activity, grouping by state; many sessions in "idle in transaction" point to a leak, many in "active" with long query_start ages point to slow queries. Check whether the number of replicas multiplied by pool size exceeds the server's connection limit.

## Remediation
Shed load first: throttle checkout traffic at the gateway so the queue of waiters drains. Then reset the pool (RESET_CONNECTION_POOL) or restart order-service pods one at a time to drop leaked connections. If the database itself refuses new sessions, terminate idle-in-transaction backends older than five minutes. Raise the pool size only after confirming the database has headroom; a bigger pool in front of a saturated database makes things worse.

## Verification
The connection gauge should fall below 40 percent within a few minutes and start moving with traffic again. Write-path p95 latency returns under 100 ms and the 500s on checkout and the gateway stop. Keep the incident open for 15 minutes to confirm the leak does not refill the pool.
