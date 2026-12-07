---
id: RB-QUEUE-001
type: runbook
title: Queue Backlog and Worker Starvation
fault_type: queue_backlog
services: order-service
severity: P3
---

## Symptoms
Orders are accepted by the API but not fulfilled: customers see "processing" for minutes. The depth of the order ingestion queue grows continuously instead of draining between peaks, and the age of the oldest message increases. API latency stays mostly normal because enqueueing is fast, which makes this failure easy to miss on request dashboards.

## Likely Causes
Consumers stopped making progress: workers deadlocked on a shared lock, a poison message is retried forever and blocks a partition, consumers are stuck in a rebalance loop, or the consumer count was scaled down. Alternatively the producer rate rose above what the consumers can process, for example during a promotion.

## Diagnosis
Compare the publish rate with the acknowledge rate; if acknowledgements dropped to zero, workers are stuck rather than slow. Look for the same message ID being redelivered repeatedly. Take a thread dump of a worker to see whether all threads wait on the same monitor. Check consumer group membership for frequent rebalances.

## Remediation
Restart the stuck workers (RESTART_SERVICE) to break deadlocks, move poison messages to the dead-letter queue, and scale consumers up to drain the backlog. If downstream systems cannot absorb the burst, drain at a controlled rate (DRAIN_QUEUE) rather than releasing everything at once.

## Verification
Queue depth should trend down steadily and the oldest-message age should fall below 30 seconds. Confirm order status transitions are happening again in the fulfilment dashboard.
