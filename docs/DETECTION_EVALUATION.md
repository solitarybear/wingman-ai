# Detection & Classification — Operational Evaluation and Fixes

During live testing of the hybrid-RAG upgrade, a `downstream_latency` fault on
`payment-service` opened incidents on services that were not faulted, and the
classifier labelled the real incident `NORMAL`. This document records how that was
measured, what caused it, what changed, and the results on held-out seeds.

Harness: [`ml/evaluation/simulator_detection_eval.py`](../ml/evaluation/simulator_detection_eval.py).
Results: [`benchmarks/results/detection_benchmark_before.json`](../benchmarks/results/detection_benchmark_before.json),
[`detection_benchmark.json`](../benchmarks/results/detection_benchmark.json),
[`detection_benchmark_low_intensity.json`](../benchmarks/results/detection_benchmark_low_intensity.json).

## 1. Why the old numbers did not hold

The models were trained **and** evaluated on a hand-written synthetic distribution
(`ml/data/generator.py`), which reported ~97.6% recall and 0% FPR. The backend,
however, scores the simulator's telemetry, which differs from that distribution:

| Signal | Synthetic "normal" used for training | What the simulator emits |
| :--- | :--- | :--- |
| `api-gateway` DB connections | 15 ± 3 | ~0 (it has no database) |
| `order-service` queue depth | 5 ± 2 | ~20 |
| `payment-service` p50 latency | 25 ± 4 ms | ~45 ms |
| Downstream fault | error rate 70–95% | `downstream_latency`: latency + timeouts, error rate unchanged |
| Downstream outage vs bad deploy | different signatures | identical metrics (errors up, latency normal) |

A window-level score on the training distribution cannot show this. So the new harness
evaluates at the level an operator sees: each trial drives the real
`ServiceMesh` metric path and the real `IncidentCorrelationEngine`, then counts
incidents.

* **Healthy trials:** no fault; any anomaly is a false alarm.
* **Fault trials:** one fault on one service, injected on its default service and on a
  random other service (the Fault Lab allows any target). Scored on detection,
  collateral false positives on other services, root-cause service, category, and
  (with `--with-agent`) the agent's final diagnosis after the investigation.
* Seeds: dev 555/600 (all choices), held-out test 20000 (intensity 0.5–1.0) and 30000
  (intensity 0.1–0.3). 70 healthy + 140 fault trials per run.

## 2. Root causes found

1. **Fleet-wide normal.** One notion of normal for six services with different operating
   points, so healthy `api-gateway`, `payment-service` and `order-service` were flagged on
   94% of scans.
2. **Isolation Forest cannot flag far out-of-range values when trained on healthy data
   only.** sklearn draws each split inside the node's training range, so a test value
   beyond it (85% error rate when healthy is 0.1–0.5%) follows the same path as the most
   extreme healthy point. On simulator data it reached **8% recall** at a usable threshold.
3. **Train/serve skew in history features.** The engine passed the scored window as its
   own history, so `error_rate_delta` was always 0 at serving time.
4. **Root-cause service picked by `set` iteration order.** `correlate_incidents` took the
   first affected service with an affected dependent, iterating a `set` of strings, whose
   order is hash-randomised per process. Primary-service accuracy was 27% or 46% depending
   on the process.
5. **Training data drifted from the simulator** (table above), so `downstream_latency`
   was classified `NORMAL` 100% of the time and `downstream_failure` as a deployment.
6. **Classifier answered `NORMAL` for windows the detector had flagged.**
7. **Overconfidence on indistinguishable faults.** A simulated fault's error rate is
   constant within a run, so gradient boosting memorised per-run intervals and was 98–100%
   confident on the downstream-outage vs bad-deploy pair while right about half the time.
8. **Simulator log gap.** Error-type faults (pool exhaustion, memory, downstream outage,
   bad deploy) were only logged by the request flow of their default service. Injected
   anywhere else, metrics degraded but nothing was logged.

## 3. Changes

| Area | Change |
| :--- | :--- |
| Training data | `generate_experiment_dataset` replays `ServiceMesh.compute_metric_point`, the exact function the live collector uses; fault targets randomised over all services. |
| Features (v2) | Service-relative: log-ratios of latency and queue depth to the service's own baseline, deltas for CPU/memory/connections, absolute saturation signals, onset features. Traffic-volume invariant. Baselines learned from healthy windows (`ml/artifacts/service_baselines.json`). |
| Detector | Mahalanobis distance under a Ledoit-Wolf covariance, fitted on healthy windows; threshold calibrated for max recall at window FPR ≤ 0.05%. Isolation Forest kept as `method="isolation_forest"`. |
| Classifier | LightGBM (class-balanced) + **top-label isotonic calibration** on held-out runs (60/20/20 run split); `exclude_normal=True` for flagged windows. |
| Correlation | History excludes the scored window; root cause = deepest anomalous service in the dependency DAG, ties by anomaly score. |
| Agent | Classifier trusted only at calibrated confidence ≥ 0.85, otherwise the retrieval vote decides. One `resolve_category()` used by the hypothesis and remediation steps; `diagnosed_category` recorded in state. |
| Simulator | Off-default error-type faults now log through the side channel. Default-target runs draw the same random numbers as before, so the RAG benchmark's incidents are byte-identical (verified). |

### Detector choice (dev data, healthy-only training)

| Detector | AUC | Recall at window FPR ≤ 0.05% | Recall, intensity 0.1–0.3 |
| :--- | ---: | ---: | ---: |
| Isolation Forest | 0.857 | 7.9% | 11.7% |
| Robust z-score (max over features) | 1.000 | 100% | 100% |
| **Mahalanobis (Ledoit-Wolf)** | 1.000 | 100% | 100% |
| LOF (novelty) | 1.000 | 100% | 100% |

Mahalanobis was chosen over the robust z-score because it accounts for correlated
metrics (p50/p95/p99 move together) at the same cost. On faults at intensity 0.1–0.3,
hand-tuned static thresholds caught 78.6% (they miss small latency, memory and queue
faults) vs 100% for the learned detector, with no false positives for either.

### Trust threshold (dev seeds, classifier + retrieval)

| Threshold | 0.5–0.75 | **0.80–0.95** | never trust classifier |
| :--- | ---: | ---: | ---: |
| Final category accuracy | 92.9% | **100%** | 100% |
| Classifier trusted | 80% | 70% | 0% |

0.85 is the middle of the best plateau. Trusting the classifier for 70% of incidents
keeps diagnosis independent of the LLM-free retrieval path for the clear-cut faults.

## 4. Results (held-out seeds)

| Metric | Before (commit 2e431a6) | After |
| :--- | ---: | ---: |
| Healthy trials raising a false incident | **100%** | **0%** |
| Healthy services flagged (per scan) | 13–94% per service | 0% |
| Fault detected on target | 100% | 100% |
| Fault trials with collateral false positives | 98.6% | 0% |
| Root-cause service correct, default / other target | 27.1% / 28.6% | **100% / 100%** |
| Classifier category correct, default / other target | 68.6% / 67.1% | 81.4% / 87.1% |
| Incident fully correct (service + category) | 15.7% / 21.4% | 81.4% / 87.1% |
| Classifier accuracy when trusted (conf ≥ 0.6 before, calibrated ≥ 0.85 after) | 77.6% | **100%** |
| **Agent final diagnosis** (classifier + retrieval) | — | **100% / 100%** |
| Same, faults at intensity 0.1–0.3 | — | 100% / 100% |

The classifier's remaining errors are all the downstream-outage vs bad-deploy pair,
which is not separable from metrics. Its calibrated confidence there is ~0.5 (0.08–0.21
at low intensity), so the agent defers to log-based retrieval, which separates them.

## 5. Limitations

* **Simulator, not production.** Healthy noise is bounded and fault signatures are
  deterministic given intensity, so detection is easy once per-service baselines are
  right. The point of this work is that the previous pipeline failed even here; real
  telemetry needs seasonality-aware baselines, which this design accommodates (refit
  `service_baselines.json`) but does not implement.
* **Constant per-run fault metrics** are a simulator artefact. Calibration handles the
  resulting overconfidence; per-window noise in the simulator would be more realistic.
* **New services** fall back to a fleet-wide baseline until baselines are refit.
* The deployment-history tool returns fixed placeholder data, so "a deploy just
  happened" cannot be used as a feature yet; it is the obvious signal for separating a
  bad deploy from a downstream outage.

## 6. Reproduce

```bash
PYTHONPATH=. python -m ml.training.train_anomaly
PYTHONPATH=. python -m ml.training.train_classifier
PYTHONPATH=. python -m ml.evaluation.simulator_detection_eval --trials 10 --seed-offset 20000 --with-agent
PYTHONPATH=. python -m ml.evaluation.simulator_detection_eval --trials 10 --seed-offset 30000 --intensity 0.1 0.3 --with-agent \
  --out benchmarks/results/detection_benchmark_low_intensity.json
```
