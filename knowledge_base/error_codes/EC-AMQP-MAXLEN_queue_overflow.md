---
id: EC-AMQP-MAXLEN
type: error_code
title: "Message queue overflow: x-max-length reached and consumer lag"
fault_type: queue_backlog
services: order-service
---

## What It Means
A queue configured with x-max-length rejects or drops messages once full; with overflow set to reject-publish the producer receives a basic.nack. In log-based brokers the equivalent symptom is consumer lag that keeps growing on a topic partition.

## Common Causes
Consumers stalled or crashed, a poison message, rebalancing loops, or producer rate above consumer capacity.

## How to Fix
Restore consumer progress, dead-letter poison messages, and scale consumers. See RB-QUEUE-001.
