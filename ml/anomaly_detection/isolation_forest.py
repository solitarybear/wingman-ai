"""Unsupervised telemetry anomaly detector (novelty detection on healthy data).

Default method: **Mahalanobis distance** under a Ledoit-Wolf shrunk covariance of
healthy, service-relative feature vectors. Isolation Forest is kept as an
alternative (``method="isolation_forest"``) because it was the original model, but
it is the wrong tool when trained on healthy data only: sklearn draws splits inside
each node's training range, so a value far outside that range (an 85% error rate
when healthy is 0.1-0.5%) follows the same path as the most extreme healthy point
and is never isolated. On simulator telemetry it reached 8% recall at the alert
threshold vs 100% for Mahalanobis (`docs/DETECTION_EVALUATION.md`).

The module keeps its historical file name so existing imports and artifact paths work.
"""

import os
import joblib
import numpy as np
from typing import Dict, List, Any, Optional
from sklearn.covariance import LedoitWolf
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from ml.features.extractor import FEATURE_NAMES, FEATURE_SET_VERSION, FEATURE_TO_METRIC


class AnomalyDetector:
    """
    Unsupervised anomaly detector fitted on healthy telemetry only.
    Produces a [0, 1] anomaly score, a calibrated alert threshold and the most
    deviating raw metrics.
    """

    DEFAULT_THRESHOLD = 0.52
    METHODS = ("mahalanobis", "isolation_forest")
    MIN_SCALE = 1e-3  # features that never move while healthy (timeout rate) still get a finite scale

    def __init__(self, model_path: Optional[str] = None, method: str = "mahalanobis"):
        if method not in self.METHODS:
            raise ValueError(f"method must be one of {self.METHODS}")
        self.method = method
        self.model: Optional[Any] = None
        self.ref_distance: float = 1.0
        self.scaler: Optional[StandardScaler] = None
        self.threshold: float = self.DEFAULT_THRESHOLD
        self.version: str = "v2.0.0"
        self.feature_set: str = FEATURE_SET_VERSION
        self.feature_names = FEATURE_NAMES

        if model_path and os.path.exists(model_path):
            self.load(model_path)

    def train(self, X: np.ndarray, contamination: float = 0.01, random_state: int = 42):
        """Fit on healthy windows only."""
        self.scaler = StandardScaler().fit(X)
        self.scaler.scale_ = np.maximum(np.asarray(X).std(axis=0), self.MIN_SCALE)
        X_scaled = self.scaler.transform(X)

        if self.method == "isolation_forest":
            self.model = IsolationForest(
                n_estimators=150,
                max_samples="auto",
                contamination=contamination,
                random_state=random_state,
                n_jobs=-1,
            )
            self.model.fit(X_scaled)
        else:
            self.model = LedoitWolf().fit(X_scaled)
            d = np.sqrt(self.model.mahalanobis(X_scaled))
            # Score 0.5 at the 99.9th percentile of healthy distances.
            self.ref_distance = float(max(np.percentile(d, 99.9), 1e-6))

    def calibrate_threshold(self, X_val: np.ndarray, y_val: np.ndarray, max_fpr: float = 0.0005) -> float:
        """Pick the threshold with the highest recall whose per-window false-positive
        rate on validation stays <= ``max_fpr``.

        The budget is per *window*: the backend scores 6 services every 5 s (~72
        windows a minute), so a 5% window FPR would page someone almost every scan.
        Among thresholds with equal recall the middle one is kept, for margin on both sides.
        """
        if self.model is None or self.scaler is None:
            return self.threshold

        norm_scores = self.score_samples(X_val)
        y_binary = (np.asarray(y_val) > 0).astype(int)
        n_neg = max(1, int(np.sum(y_binary == 0)))
        n_pos = max(1, int(np.sum(y_binary == 1)))

        feasible = []
        for th in np.linspace(0.30, 0.99, 277):
            preds = norm_scores >= th
            fpr = float(np.sum(preds & (y_binary == 0))) / n_neg
            if fpr <= max_fpr:
                feasible.append((float(np.sum(preds & (y_binary == 1))) / n_pos, float(th)))
        if not feasible:
            return self.threshold
        best_recall = max(r for r, _ in feasible)
        ties = sorted(th for r, th in feasible if r == best_recall)
        self.threshold = round(ties[len(ties) // 2], 4)
        return self.threshold

    def score_samples(self, X: np.ndarray) -> np.ndarray:
        """Anomaly score in [0, 1]; higher is more anomalous."""
        X_scaled = self.scaler.transform(np.atleast_2d(X))
        if self.method == "isolation_forest":
            # decision_function: ~+0.5 normal ... ~-0.5 severe anomaly
            return np.clip(0.5 - self.model.decision_function(X_scaled), 0.0, 1.0)
        d = np.sqrt(np.maximum(self.model.mahalanobis(X_scaled), 0.0))
        return d / (d + self.ref_distance)

    def predict_anomaly(self, vector: np.ndarray, raw_point: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Takes a 1D feature vector and returns calibrated anomaly score,
        boolean anomaly flag, and list of abnormal features.
        """
        if self.model is None or self.scaler is None:
            # Fallback heuristic if model not yet loaded/trained
            return self._heuristic_fallback(vector)

        X = vector.reshape(1, -1)
        X_scaled = self.scaler.transform(X)
        normalized_score = float(self.score_samples(X)[0])

        is_anomaly = normalized_score >= self.threshold

        # Find top abnormal features via z-score deviation from scaler mean
        deviations = np.abs(X_scaled[0])

        # Report the raw metric an operator recognises (e.g. latency_p95 = 3420 ms), not the
        # internal log-ratio, and each metric at most once.
        abnormal_features = []
        seen = set()
        for idx in np.argsort(deviations)[::-1]:
            if deviations[idx] <= 1.8 or len(abnormal_features) >= 3:  # significant deviation threshold
                break
            feat_name = self.feature_names[idx]
            metric = FEATURE_TO_METRIC.get(feat_name, feat_name)
            if metric in seen:
                continue
            seen.add(metric)
            value = raw_point.get(metric) if raw_point else None
            abnormal_features.append({
                "feature": metric,
                "value": float(value if value is not None else vector[idx]),
                "deviation_sigma": round(float(deviations[idx]), 2),
                "model_feature": feat_name,
            })

        return {
            "is_anomaly": is_anomaly,
            "anomaly_score": round(normalized_score, 4),
            "threshold": self.threshold,
            "abnormal_features": abnormal_features,
            "model_version": self.version,
        }

    def _heuristic_fallback(self, vector: np.ndarray) -> Dict[str, Any]:
        # Fast statistical heuristic; indices follow FEATURE_NAMES (v2, service-relative).
        cpu, mem, err = vector[0], vector[1], vector[4]
        p95_lr, db, queue_lr, timeout = vector[6], vector[8], vector[10], vector[11]

        score = 0.1
        abnormal = []
        if db > 85:
            score += 0.7
            abnormal.append({"feature": "db_connections", "value": float(db), "deviation_sigma": 4.5})
        if err > 0.05:
            score += 0.5
            abnormal.append({"feature": "error_rate", "value": float(err), "deviation_sigma": 5.0})
        if cpu > 90:
            score += 0.6
            abnormal.append({"feature": "cpu_utilization", "value": float(cpu), "deviation_sigma": 4.0})
        if mem > 90:
            score += 0.6
            abnormal.append({"feature": "memory_utilization", "value": float(mem), "deviation_sigma": 3.8})
        if p95_lr > 1.6:  # p95 more than ~5x the service's own baseline
            score += 0.5
            abnormal.append({"feature": "latency_p95", "value": float(p95_lr), "deviation_sigma": 4.2})
        if queue_lr > 3.0 or timeout > 0.05:
            score += 0.5
            abnormal.append({"feature": "queue_depth" if queue_lr > 3.0 else "timeout_rate", "value": float(max(queue_lr, timeout)), "deviation_sigma": 4.0})

        score = min(1.0, score)
        return {
            "is_anomaly": score >= self.threshold,
            "anomaly_score": round(score, 4),
            "threshold": self.threshold,
            "abnormal_features": abnormal,
            "model_version": "heuristic-baseline",
        }

    def save(self, filepath: str):
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        joblib.dump({
            "model": self.model,
            "scaler": self.scaler,
            "threshold": self.threshold,
            "version": self.version,
            "feature_set": self.feature_set,
            "method": self.method,
            "ref_distance": self.ref_distance,
        }, filepath)

    def load(self, filepath: str):
        data = joblib.load(filepath)
        self.model = data["model"]
        self.scaler = data["scaler"]
        self.threshold = data.get("threshold", self.DEFAULT_THRESHOLD)
        self.version = data.get("version", "v1.0.0")
        self.feature_set = data.get("feature_set", "v1-raw")
        self.method = data.get("method", "isolation_forest")
        self.ref_distance = data.get("ref_distance", 1.0)


anomaly_detector = AnomalyDetector()
