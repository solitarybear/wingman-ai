---
id: RB-THREAD-001
type: runbook
title: Thread Pool and Event Loop Exhaustion
fault_type: thread_pool_exhaustion
services: checkout-service, payment-service
severity: P2
---

## Symptoms
Requests queue inside the service before any work starts. Processor usage is low or moderate, yet latency rises and health checks time out. Thread dumps show every worker thread waiting on the same kind of blocking call, or an asynchronous runtime reports that its event loop was blocked.

## Likely Causes
A blocking call (synchronous HTTP client, file I/O, a sleep) was introduced into an asynchronous code path; worker threads wait on a slow dependency without a timeout; or the pool was sized for a lower request rate.

## Diagnosis
Take a thread dump or async task dump and group threads by stack. Low CPU combined with all workers busy means they are waiting, not computing; contrast with RB-CPU-001 where processor time is the bottleneck.

## Remediation
Add timeouts to the blocking call, move it to a dedicated executor, or roll back the change that introduced it. Increase the pool size only as a temporary measure.

## Verification
Queued request count returns to zero and worker threads show a mix of states again.
