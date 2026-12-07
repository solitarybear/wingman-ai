---
id: EC-LINUX-ENOSPC
type: error_code
title: "ENOSPC: No space left on device"
fault_type: disk_pressure
services: order-service
---

## What It Means
"OSError: [Errno 28] No space left on device" means a write failed because the filesystem has no free blocks or no free inodes. PostgreSQL reports "could not extend file" for the same condition.

## Common Causes
Unrotated logs, accumulating dumps, retained WAL, or many small files exhausting inodes.

## How to Fix
Free space, fix rotation, check inode usage with df -i, and expand the volume if needed. See RB-DISK-001.
