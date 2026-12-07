# Wingman AI — Machine Learning Engine Design

The ML subsystem performs deterministic, statistically rigorous incident detection and classification. It operates under the mandate:
> **"Machine learning detects WHAT is going wrong."**

```
Telemetry Window (15s - 60s) 
  --> Feature Extractor (13 features + rolling stats) 
    --> Isolation Forest (Unsupervised Anomaly Score)
    --> LightGBM (Supervised 7-class Fault Classifier)
    --> CUSUM Change-point Detector (Abrupt shift flag)
```

---

## 1. Feature Engineering Specification (v2, service-relative)

> Revised after the operational evaluation in [`DETECTION_EVALUATION.md`](DETECTION_EVALUATION.md):
> the v1 raw features compared every service with one fleet-wide "normal" and made
> healthy services look anomalous.

For each service window (sampled every 5 s), `ml/features/extractor.py` builds 16
features relative to that service's **learned healthy baseline** (per-service medians,
`ml/artifacts/service_baselines.json`). History is the windows *before* the scored one,
identically at training and serving time. Request rate is deliberately excluded: traffic
level is set by the operator and is not a fault signal.

| Feature | Definition |
|---------|-----------|
| `cpu_utilization`, `memory_utilization`, `db_connections` | Absolute %, because saturation is absolute |
| `cpu_delta_vs_baseline`, `memory_delta_vs_baseline`, `db_connections_delta_vs_baseline` | value − service baseline |
| `error_rate`, `timeout_rate` | Fractions (healthy ≈ 0) |
| `latency_p50/p95/p99_log_ratio` | $\log((x+1)/(b+1))$ against the service baseline $b$ |
| `queue_depth_log_ratio` | same, for queue depth |
| `latency_dispersion_ratio` | p95 / p50 (CPU contention widens it, slow dependencies shift p50) |
| `error_rate_delta` | error rate − previous window |
| `latency_p95_onset_log_ratio` | p95 against the mean of the previous 5 windows |
| `saturation_max` | max(cpu, memory, db) / 100 |

**Training data** comes from `ServiceMesh.compute_metric_point`, the same function the
live collector runs, with faults injected on randomly chosen services.

---

## 2. Model 1: Unsupervised Anomaly Detection (Mahalanobis; Isolation Forest baseline)
- **Algorithm**: Mahalanobis distance under a Ledoit-Wolf shrunk covariance of standardised
  healthy feature vectors (`method="mahalanobis"`, default). `IsolationForest` remains
  available as `method="isolation_forest"`.
- **Why not Isolation Forest**: trained on healthy data only, a value far outside the
  training range is routed with the most extreme healthy point and never isolated; it
  reached 8% recall at a usable threshold on simulator telemetry vs 100% for Mahalanobis.
- **Training set**: healthy windows only. Features that never move while healthy get a
  minimum scale (1e-3) so a first timeout still registers.
- **Scoring**: $d$ = Mahalanobis distance; anomaly score $= d / (d + d_{ref})$ with $d_{ref}$
  the 99.9th percentile of healthy training distances (score 0.5 there).
- **Threshold**: chosen on a separate validation draw for the highest recall at a
  per-window FPR ≤ 0.05% (the backend scores ~72 windows a minute); currently 0.735.
- **Explainability**: the three most deviating features are reported as the raw metric
  an operator recognises (`latency_p95 = 3420`), not the internal log-ratio.

---

## 3. Model 2: Supervised Fault Classification (LightGBM)
- **Algorithm**: `lightgbm.LGBMClassifier` (class-balanced) with **top-label isotonic calibration** fitted on held-out runs (60/20/20 split by run). For windows the detector flagged, `NORMAL` is excluded and probabilities renormalised; the calibrated confidence is what the agent compares with its 0.85 trust threshold.
- **Classes**:
  0. `NORMAL`
  1. `DB_POOL_EXHAUSTION`
  2. `CPU_SATURATION`
  3. `MEMORY_PRESSURE`
  4. `DOWNSTREAM_API_FAILURE`
  5. `QUEUE_BACKLOG`
  6. `DEPLOYMENT_REGRESSION`
- **Dataset Strategy**:
  - Training datasets are generated through randomized, controlled fault-injection runs with diverse intensities (0.3 to 1.0) and durations.
  - **Group-aware splitting**: Train/validation splits are grouped by entire experiment runs rather than individual consecutive rows, preventing temporal leakage.
- **Evaluation & Baseline Comparison**:
  - LightGBM is compared directly against a baseline `RandomForestClassifier` and static heuristic rules.
  - Metrics tracked: Macro-Precision, Macro-Recall, Macro-F1, Multi-class Log Loss, Confusion Matrix.
  - Calibrated class probabilities generated via softmax output.

---

## 4. Model 3: Change-Point Detection (CUSUM)
- Cumulative Sum control chart implemented in Python/NumPy for critical latency and error-rate time-series.
- Used to pinpoint the exact second a degradation began, providing an accurate `start_timestamp` for the incident timeline.

---

## 5. Model Management & MLflow
- Artifacts: Trained model files (`isolation_forest.joblib`, `lightgbm_model.joblib`), scaler (`scaler.joblib`), and feature metadata (`feature_names.json`).
- Experiment tracking in `./mlruns`: parameters, datasets, metrics, and confusion matrix artifacts logged for every training iteration.
