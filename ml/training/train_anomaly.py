"""Train the telemetry anomaly detector on healthy simulator telemetry.

1. Generate simulator-sourced runs (healthy + faulted), learn each service's baseline
   from the healthy training windows, and save it (`ml/artifacts/service_baselines.json`).
2. Fit the detector (Mahalanobis / Ledoit-Wolf by default) on healthy, service-relative
   feature vectors only.
3. Calibrate the alert threshold on a separate validation draw (different seed) for the
   highest recall at a per-window false-positive rate <= 0.05%.
"""

import numpy as np

from ml.anomaly_detection.isolation_forest import AnomalyDetector
from ml.data.generator import generate_experiment_dataset, healthy_points
from ml.features.extractor import feature_extractor, learn_baselines

TRAIN_SEED = 42
VAL_SEED = 4242


def train_anomaly_model(num_runs: int = 20, windows: int = 24, method: str = "mahalanobis", save: bool = True):
    print("[ML] Generating simulator-sourced telemetry (train seed 42, validation seed 4242)...")
    train_df = generate_experiment_dataset(num_runs_per_class=num_runs, samples_per_run=windows, random_seed=TRAIN_SEED)
    val_df = generate_experiment_dataset(num_runs_per_class=max(6, num_runs // 2), samples_per_run=windows, random_seed=VAL_SEED)

    baselines = learn_baselines(healthy_points(train_df))
    feature_extractor.set_baselines(baselines)
    path = feature_extractor.save_baselines()
    print(f"[ML] Learned per-service baselines for {len(baselines) - 1} services -> {path}")

    X_train_all = feature_extractor.extract_dataframe(train_df.to_dict(orient="records")).values
    X_train = X_train_all[train_df["label"].values == 0]
    X_val = feature_extractor.extract_dataframe(val_df.to_dict(orient="records")).values
    y_val = val_df["label"].values
    print(f"[ML] Healthy training windows: {len(X_train)}; validation windows: {len(X_val)} ({int((y_val > 0).sum())} faulted)")

    detector = AnomalyDetector(method=method)
    detector.train(X_train, contamination=0.01, random_state=42)
    th = detector.calibrate_threshold(X_val, y_val, max_fpr=0.0005)

    scores = detector.score_samples(X_val)
    pred = scores >= th
    neg, pos = y_val == 0, y_val > 0
    print(f"[ML] Threshold {th:.4f}: validation window FPR {pred[neg].mean():.4%}, recall {pred[pos].mean():.2%}")

    if save:
        artifact_path = "ml/artifacts/isolation_forest.joblib"  # historical name, kept for compatibility
        detector.save(artifact_path)
        print(f"[ML] Saved {method} detector artifact to {artifact_path}")
    return detector


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--method", default="mahalanobis", choices=AnomalyDetector.METHODS)
    ap.add_argument("--out", help="save to this path instead of the default artifact")
    a = ap.parse_args()
    det = train_anomaly_model(method=a.method, save=not a.out)
    if a.out:
        det.save(a.out)
        print(f"[ML] Saved {a.method} detector to {a.out}")
