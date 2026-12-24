"""Phase 2 tests: Quantitative engine validation, regime separation, RSI consolidation & walk-forward stability."""

from __future__ import annotations

import numpy as np
import pandas as pd

import app as flask_app
from intelligence.regime_stability import (
    compute_regime_transitions,
    evaluate_walk_forward_stability,
)
from intelligence.technical_analysis import compute_rsi


def test_rsi_consolidated_single_source():
    assert flask_app.compute_rsi is compute_rsi


def test_nifty_50_catalog_exposed():
    assert len(flask_app.ALL_NIFTY_50_TICKERS) == 50
    assert "RELIANCE.NS" in flask_app.ALL_NIFTY_50_TICKERS


def test_parameter_validation_rejects_bad_inputs():
    client = flask_app.app.test_client()
    assert client.get("/api/data?k=1").status_code == 400
    assert client.get("/api/data?k=99").status_code == 400
    assert client.get("/api/data?vol_win=abc").status_code == 400
    assert client.get("/api/data?vol_win=1").status_code == 400
    assert client.get("/api/data?mode=invalid").status_code == 400


def test_regime_modes_index_portfolio_individual():
    client = flask_app.app.test_client()
    for mode, extra in [
        ("portfolio", ""),
        ("index", ""),
        ("individual", "&benchmark=RELIANCE.NS"),
    ]:
        res = client.get(f"/api/data?k=3&mode={mode}{extra}")
        assert res.status_code == 200
        data = res.get_json()
        assert data["regime_mode"] == mode
        assert "stability" in data
        assert data["stability"]["walk_forward_evaluated"] is True
        assert len(data["available_nifty50"]) == 50


def test_walk_forward_stability_no_leakage():
    rng = np.random.default_rng(7)
    # 3 distinct synthetic feature regimes over 450 days
    r0 = rng.normal(loc=[-1.0, 2.0, -1.0, 0.0, 30.0, 0.9], scale=0.3, size=(150, 6))
    r1 = rng.normal(loc=[0.0, 0.8, 0.1, 0.05, 50.0, 1.0], scale=0.3, size=(150, 6))
    r2 = rng.normal(loc=[1.0, 0.6, 1.0, 0.2, 68.0, 1.1], scale=0.3, size=(150, 6))
    X = np.vstack([r0, r1, r2])

    res = evaluate_walk_forward_stability(X, k=3, min_train_size=252, step_size=63)
    assert res["walk_forward_evaluated"] is True
    assert res["folds"] >= 3
    assert res["oos_observations"] == 450 - 252
    assert res["transition_count"] >= 0

    t = compute_regime_transitions(np.array([0, 0, 1, 1, 2, 2]))
    assert t["transition_count"] == 2
