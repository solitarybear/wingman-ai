import os
import joblib
import numpy as np
from typing import Dict, List, Any, Optional
from lightgbm import LGBMClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from ml.features.extractor import FEATURE_NAMES, FEATURE_SET_VERSION


CLASS_MAPPING = {
    0: "NORMAL",
    1: "DB_POOL_EXHAUSTION",
    2: "CPU_SATURATION",
    3: "MEMORY_PRESSURE",
    4: "DOWNSTREAM_API_FAILURE",
    5: "QUEUE_BACKLOG",
    6: "DEPLOYMENT_REGRESSION",
}

REV_CLASS_MAPPING = {v: k for k, v in CLASS_MAPPING.items()}


class IncidentClassifier:
    """
    Supervised Incident Classifier trained on controlled fault injections.
    Predicts the exact category of production failure using LightGBM.
    """

    def __init__(self, model_path: Optional[str] = None):
        self.model: Optional[LGBMClassifier] = None
        self.baseline_rf: Optional[RandomForestClassifier] = None
        self.version: str = "v2.0.0"
        self.feature_set: str = FEATURE_SET_VERSION
        self.feature_names = FEATURE_NAMES
        self.classes = CLASS_MAPPING
        self.metrics_cache: Dict[str, Any] = {}
        # Top-label calibration (per predicted fault class), fitted on held-out runs.
        self.calibrators: Dict[int, IsotonicRegression] = {}

        if model_path and os.path.exists(model_path):
            self.load(model_path)

    def _fault_probs(self, X: np.ndarray):
        P = self.model.predict_proba(X).astype(float)
        classes = [int(c) for c in self.model.classes_]
        if 0 in classes and len(classes) > 1:
            P[:, classes.index(0)] = 0.0
        P = P / np.clip(P.sum(axis=1, keepdims=True), 1e-12, None)
        return np.array(classes)[P.argmax(axis=1)], P.max(axis=1)

    def calibrate(self, X_cal: np.ndarray, y_cal: np.ndarray, min_samples: int = 20) -> Dict[str, Any]:
        """Top-label calibration on held-out runs: for each predicted fault class, map the
        raw confidence to the observed accuracy of that prediction.

        Gradient boosting is over-confident when classes are indistinguishable but the
        training runs are not (in the simulator a fault's error rate is constant within a
        run, so trees memorise per-run intervals). Calibrated, a confidence of 0.6 means
        "right about 60% of the time on unseen runs", which is what the agent's trust
        threshold needs.
        """
        mask = np.asarray(y_cal) > 0
        pred, conf = self._fault_probs(X_cal[mask])
        correct = (pred == np.asarray(y_cal)[mask]).astype(float)
        self.calibrators = {}
        report = {}
        for c in np.unique(pred):
            sel = pred == c
            if sel.sum() < min_samples:
                continue
            self.calibrators[int(c)] = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(conf[sel], correct[sel])
            report[CLASS_MAPPING[int(c)]] = {"n": int(sel.sum()), "precision": round(float(correct[sel].mean()), 4)}
        self.metrics_cache["calibration"] = report
        return report

    def train(self, X_train: np.ndarray, y_train: np.ndarray, X_val: np.ndarray, y_val: np.ndarray):
        # 1. Train Optimized LightGBM
        self.model = LGBMClassifier(
            n_estimators=120,
            learning_rate=0.04,
            num_leaves=45,
            min_child_samples=8,
            subsample=0.85,
            colsample_bytree=0.85,
            class_weight="balanced",
            random_state=42,
            n_jobs=-1,
            verbosity=-1,
        )
        self.model.fit(X_train, y_train)

        # 2. Train baseline Random Forest for comparison
        self.baseline_rf = RandomForestClassifier(
            n_estimators=50,
            random_state=42,
            n_jobs=-1,
        )
        self.baseline_rf.fit(X_train, y_train)

        # 3. Compute metrics on validation set
        y_pred = self.model.predict(X_val)
        y_pred_rf = self.baseline_rf.predict(X_val)

        lgbm_f1 = float(f1_score(y_val, y_pred, average="macro", zero_division=0))
        rf_f1 = float(f1_score(y_val, y_pred_rf, average="macro", zero_division=0))
        cm = confusion_matrix(y_val, y_pred).tolist()

        # Feature importance
        importances = self.model.feature_importances_
        feature_imp = [
            {"feature": feat, "importance": float(imp)}
            for feat, imp in zip(self.feature_names, importances)
        ]
        feature_imp.sort(key=lambda x: x["importance"], reverse=True)

        self.metrics_cache = {
            "lgbm_macro_f1": round(lgbm_f1, 4),
            "rf_baseline_macro_f1": round(rf_f1, 4),
            "confusion_matrix": cm,
            "feature_importance": feature_imp,
            "class_names": list(CLASS_MAPPING.values()),
        }

    def predict(self, vector: np.ndarray, exclude_normal: bool = False) -> Dict[str, Any]:
        """
        Takes a 1D feature vector and returns predicted class and probability distribution.

        ``exclude_normal=True`` is for windows the anomaly detector already flagged:
        the class distribution is renormalised over the fault classes, so the answer is
        "which fault does this look like, and how sure", never "NORMAL". When two fault
        classes are indistinguishable from metrics (e.g. a downstream outage and a bad
        deploy both show up as errors with normal latency) the confidence is ~0.5, which
        is the agent's cue to rely on log evidence and retrieval.
        """
        if self.model is None:
            return self._heuristic_fallback(vector, exclude_normal)

        X = vector.reshape(1, -1)
        probabilities = self.model.predict_proba(X)[0].astype(float)
        classes = [int(c) for c in self.model.classes_]
        if exclude_normal and 0 in classes and len(classes) > 1:
            probabilities[classes.index(0)] = 0.0
            total = probabilities.sum()
            probabilities = probabilities / total if total > 0 else np.full(len(classes), 1.0 / len(classes))
        best = int(np.argmax(probabilities))
        pred_class_idx = classes[best]
        raw_confidence = float(probabilities[best])
        confidence = raw_confidence
        if exclude_normal and pred_class_idx in self.calibrators:
            confidence = float(self.calibrators[pred_class_idx].predict([raw_confidence])[0])

        pred_name = CLASS_MAPPING.get(pred_class_idx, "UNKNOWN")
        prob_dict = {
            CLASS_MAPPING.get(c, f"CLASS_{c}"): round(float(prob), 4)
            for c, prob in zip(classes, probabilities)
        }

        return {
            "predicted_class": pred_name,
            "confidence": round(confidence, 4),
            "raw_confidence": round(raw_confidence, 4),
            "calibrated": confidence != raw_confidence or pred_class_idx in self.calibrators,
            "class_probabilities": prob_dict,
            "model_version": self.version,
        }

    def _heuristic_fallback(self, vector: np.ndarray, exclude_normal: bool = False) -> Dict[str, Any]:
        # Indices follow ml.features.extractor.FEATURE_NAMES (v2, service-relative).
        cpu, mem, err = vector[0], vector[1], vector[4]
        p50_lr, p95_lr = vector[5], vector[6]
        db, queue_lr, timeout = vector[8], vector[10], vector[11]

        pred = "NORMAL"
        confidence = 0.90

        if db > 80:
            pred, confidence = "DB_POOL_EXHAUSTION", 0.96
        elif cpu > 85:
            pred, confidence = "CPU_SATURATION", 0.94
        elif mem > 85:
            pred, confidence = "MEMORY_PRESSURE", 0.92
        elif queue_lr > 4.0:  # ~50x the service's normal queue depth
            pred, confidence = "QUEUE_BACKLOG", 0.89
        elif (p50_lr > 2.0 and timeout > 0.05) or (err > 0.4 and p95_lr > 2.0):
            pred, confidence = "DOWNSTREAM_API_FAILURE", 0.80
        elif err > 0.05:
            pred, confidence = "DEPLOYMENT_REGRESSION", 0.55  # metrics alone cannot rule out a downstream outage
        elif exclude_normal:
            pred, confidence = "DOWNSTREAM_API_FAILURE", 0.3

        probs = {name: (confidence if name == pred else (1 - confidence) / 6.0) for name in CLASS_MAPPING.values()}
        return {
            "predicted_class": pred,
            "confidence": round(confidence, 4),
            "class_probabilities": {k: round(v, 4) for k, v in probs.items()},
            "model_version": "heuristic-rule-baseline",
        }

    def save(self, filepath: str):
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        joblib.dump({
            "model": self.model,
            "baseline_rf": self.baseline_rf,
            "version": self.version,
            "feature_set": self.feature_set,
            "metrics": self.metrics_cache,
            "calibrators": self.calibrators,
        }, filepath)

    def load(self, filepath: str):
        data = joblib.load(filepath)
        self.model = data["model"]
        self.baseline_rf = data.get("baseline_rf")
        self.version = data.get("version", "v1.0.0")
        self.feature_set = data.get("feature_set", "v1-raw")
        self.calibrators = data.get("calibrators", {})
        self.metrics_cache = data.get("metrics", {})


incident_classifier = IncidentClassifier()
