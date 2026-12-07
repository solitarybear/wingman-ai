"""Train the fault classifier on simulator-sourced telemetry (group split by run)."""

import os

import mlflow
import numpy as np
from sklearn.model_selection import GroupShuffleSplit

from ml.classification.classifier import CLASS_MAPPING, IncidentClassifier
from ml.data.generator import generate_experiment_dataset, healthy_points
from ml.features.extractor import DEFAULT_BASELINE_PATH, feature_extractor, learn_baselines


def train_classifier_model(num_runs: int = 25, windows: int = 24):
    print("[ML] Generating simulator-sourced multi-class dataset...")
    df = generate_experiment_dataset(num_runs_per_class=num_runs, samples_per_run=windows, random_seed=42)
    if not os.path.exists(DEFAULT_BASELINE_PATH):
        # Normally written by train_anomaly; learn it here if the classifier is trained alone.
        feature_extractor.set_baselines(learn_baselines(healthy_points(df)))
        feature_extractor.save_baselines()
    print(f"[ML] Total dataset size: {len(df)} windows across {df['run_id'].nunique()} runs.")

    X = feature_extractor.extract_dataframe(df.to_dict(orient="records")).values
    y = df["label"].values
    groups = df["run_id"].values

    # Group-aware 60/20/20 split by run: fit / calibrate confidence / validate.
    gss = GroupShuffleSplit(n_splits=1, test_size=0.4, random_state=42)
    train_idx, rest_idx = next(gss.split(X, y, groups=groups))
    cal_rel, val_rel = next(GroupShuffleSplit(n_splits=1, test_size=0.5, random_state=7).split(X[rest_idx], y[rest_idx], groups=groups[rest_idx]))
    cal_idx, val_idx = rest_idx[cal_rel], rest_idx[val_rel]
    X_train, y_train = X[train_idx], y[train_idx]
    X_val, y_val = X[val_idx], y[val_idx]
    print(f"[ML] Group-split runs: train {len(np.unique(groups[train_idx]))}, calibration {len(np.unique(groups[cal_idx]))}, "
          f"validation {len(np.unique(groups[val_idx]))}")

    os.environ["MLFLOW_ALLOW_FILE_STORE"] = "true"
    mlflow.set_tracking_uri("sqlite:///mlflow.db")
    mlflow.set_experiment("wingman_incident_classifier")

    with mlflow.start_run(run_name="lightgbm_v2_service_relative"):
        classifier = IncidentClassifier()
        classifier.train(X_train, y_train, X_val, y_val)
        cal = classifier.calibrate(X[cal_idx], y[cal_idx])
        print("[ML] Held-out precision per predicted fault class: " + ", ".join(f"{k} {v['precision']:.2f}" for k, v in cal.items()))
        macro_f1 = classifier.metrics_cache["lgbm_macro_f1"]
        rf_f1 = classifier.metrics_cache["rf_baseline_macro_f1"]
        print(f"[ML] LightGBM validation macro-F1: {macro_f1:.4f} (Random Forest baseline {rf_f1:.4f})")
        mlflow.log_metric("val_macro_f1", macro_f1)
        mlflow.log_metric("baseline_rf_macro_f1", rf_f1)
        mlflow.log_param("model_type", "LightGBM")
        mlflow.log_param("feature_set", classifier.feature_set)
        mlflow.log_param("num_classes", len(CLASS_MAPPING))

        artifact_path = "ml/artifacts/lightgbm_model.joblib"
        classifier.save(artifact_path)
        print(f"[ML] Saved LightGBM classifier artifact to {artifact_path}")
    return classifier


if __name__ == "__main__":
    train_classifier_model()
