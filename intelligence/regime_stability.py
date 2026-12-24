"""
Walk-forward regime clustering and stability evaluation (no look-ahead bias).

Fits StandardScaler and KMeans strictly on historical training windows and
evaluates regime assignments on subsequent out-of-sample windows.
"""

from __future__ import annotations

from typing import Dict, List

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler


def compute_regime_transitions(labels: np.ndarray) -> Dict:
    """Measure regime switching frequency and average persistence (in bars)."""
    if len(labels) < 2:
        return {"transition_count": 0, "transition_rate": 0.0, "avg_persistence_days": float(len(labels))}
    switches = int(np.sum(labels[1:] != labels[:-1]))
    rate = switches / (len(labels) - 1)
    avg_persist = len(labels) / (switches + 1)
    return {
        "transition_count": switches,
        "transition_rate": round(float(rate), 4),
        "avg_persistence_days": round(float(avg_persist), 2),
    }


def evaluate_walk_forward_stability(
    X: np.ndarray,
    k: int = 3,
    min_train_size: int = 252,
    step_size: int = 252,
    random_state: int = 42,
) -> Dict:
    """
    Expanding-window walk-forward K-Means evaluation.

    Guarantees zero future-data leakage: each out-of-sample test slice is
    scaled and clustered solely using the model fitted on observations
    strictly preceding that slice.
    """
    n = len(X)
    if n < min_train_size + step_size or k < 2:
        return {
            "walk_forward_evaluated": False,
            "reason": f"Insufficient observations ({n}) for walk-forward evaluation (need >= {min_train_size + step_size}).",
            "oos_observations": 0,
            "oos_silhouette": None,
            "folds": 0,
            "transition_count": 0,
            "transition_rate": 0.0,
            "avg_persistence_days": 0.0,
        }

    oos_features: List[np.ndarray] = []
    oos_labels: List[int] = []
    folds = 0

    train_end = min_train_size
    while train_end < n:
        test_end = min(n, train_end + step_size)
        X_train = X[:train_end]
        X_test = X[train_end:test_end]

        scaler = StandardScaler()
        X_train_s = scaler.fit_transform(X_train)
        X_test_s = scaler.transform(X_test)

        km = KMeans(n_clusters=k, random_state=random_state, n_init=3)
        km.fit(X_train_s)

        # Align cluster ordering deterministically by centroid mean norm (approx volatility/return ordering)
        order = np.argsort(km.cluster_centers_[:, 2] if km.cluster_centers_.shape[1] > 2 else km.cluster_centers_[:, 0])
        remap = {int(orig): int(new_idx) for new_idx, orig in enumerate(order)}
        raw_preds = km.predict(X_test_s)
        aligned_preds = [remap[int(p)] for p in raw_preds]

        oos_features.append(X_test_s)
        oos_labels.extend(aligned_preds)
        folds += 1
        train_end = test_end

    labels_arr = np.asarray(oos_labels, dtype=int)
    feats_arr = np.vstack(oos_features)
    unique_labels = np.unique(labels_arr)
    oos_sil = None
    if len(unique_labels) >= 2 and len(labels_arr) > len(unique_labels):
        oos_sil = round(float(silhouette_score(feats_arr, labels_arr)), 4)

    trans = compute_regime_transitions(labels_arr)
    return {
        "walk_forward_evaluated": True,
        "folds": folds,
        "oos_observations": int(len(labels_arr)),
        "oos_silhouette": oos_sil,
        **trans,
    }
