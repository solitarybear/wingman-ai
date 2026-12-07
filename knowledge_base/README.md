# Knowledge Base

The corpus the investigation agent retrieves from: **56 documents → 244 section chunks**.

| Folder | Count | What it contains | Typical vocabulary |
| :--- | ---: | :--- | :--- |
| `runbooks/` | 18 | Symptoms, likely causes, diagnosis, remediation, verification | Conceptual: "pool exhaustion", "compute starvation" |
| `postmortems/` | 20 | Past incidents: summary, impact, timeline, root cause, follow-ups | Narrative: "the database started rejecting logins" |
| `error_codes/` | 18 | What an error string means, common causes, how to fix | Literal: `FATAL: sorry, too many clients already` |

Documents cover the 7 fault families the simulator can inject **plus 10 that it never
produces** (lock contention, slow queries, DNS, TLS, disk, cache stampede, rate limiting,
retry storms, thread-pool exhaustion, runtime config changes). Those are realistic hard
negatives: a lock-contention runbook also talks about connections and timeouts.

## Document format

```markdown
---
id: RB-DB-001                      # unique; used in chunk ids and citations
type: runbook                      # runbook | postmortem | error_code
title: Database Connection Pool Exhaustion
fault_type: db_pool_exhaustion     # the fault family this document explains
services: order-service, checkout-service
severity: P1                       # optional
---

## Symptoms
...
```

Each `## ` section becomes one chunk with id `{id}#{slug(section)}`, e.g.
`RB-DB-001#symptoms`. The indexed text is `"{title} — {section}\n{content}"`, so short
sections keep their context. Editing a section changes its content hash; on the next
start the pgvector store re-embeds only changed chunks.

## Vocabulary mismatch is deliberate

Real logs and runbooks describe the same failure in different words. The corpus keeps
literal error strings mostly in `error_codes/`, while runbooks and postmortems use
prose. Some simulator log lines (`simulator/faults/log_catalog.py`) appear nowhere in
the corpus, e.g. `OrderRepository.create failed: could not obtain a database session
within 2.5s (waiters=42)`; a retriever has to connect it to "connection pool exhaustion"
without shared keywords.

## Labelled evaluation set — `eval/retrieval_eval.jsonl`

64 queries, 146 relevant-chunk labels. One JSON object per line:

```json
{"qid": "q005", "type": "log_paraphrase", "fault_type": "db_pool_exhaustion",
 "query": "OrderRepository.create failed: could not obtain a database session within 2.5s (waiters=42)",
 "relevant": ["RB-DB-001#symptoms", "EC-SQLA-QUEUEPOOL#what-it-means", "EC-HIKARI-001#what-it-means"]}
```

| `type` | n | How it was written |
| :--- | ---: | :--- |
| `log_exact` | 23 | A log line whose error string (or its substance) appears in an error-code reference |
| `log_paraphrase` | 19 | A log line phrased the way a different library or service would, with little lexical overlap |
| `metric` | 10 | A metric description in the style of the agent's query builder |
| `symptom` | 12 | What an on-call engineer would type after looking at dashboards |

**Labelling protocol.** A chunk is relevant if an on-call engineer who reads it would
identify the cause or know what to check next for that signal: the error-code
explanation for that error, the runbook's symptoms (or diagnosis) section for that
pattern, and the postmortem sections describing that specific incident. 1–3 labels per
query. The set was written **before any retriever was run** and has not been edited to
suit results; `agent/tests/test_retrieval.py` verifies every label points at a real chunk.

## Adding documents

1. Add a markdown file with the front matter above to the matching folder.
2. If it should be found by a new kind of query, add labelled queries to the eval set.
3. Run `PYTHONPATH=. pytest agent/tests/test_retrieval.py` and
   `PYTHONPATH=. python -m benchmarks.benchmark_retrieval` to see the effect.
