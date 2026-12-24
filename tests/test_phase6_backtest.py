"""Phase 6 tests: Point-in-time backtesting, forward returns, drawdown, turnover, tx costs & regime breakdown."""

from __future__ import annotations

import numpy as np
import pandas as pd

from intelligence.backtest import (
    compute_max_drawdown,
    evaluate_recommendation_history,
)


def test_max_drawdown_computation():
    rets = pd.Series([0.10, -0.20, 0.05])
    dd = compute_max_drawdown(rets)
    assert dd <= -19.9 and dd >= -20.1


def test_backtest_horizons_alpha_turnover_and_regimes():
    dates = pd.date_range("2025-01-01", periods=120, freq="B")
    stock_a = pd.Series(np.linspace(100.0, 140.0, 120), index=dates)
    nifty = pd.Series(np.linspace(20000.0, 21000.0, 120), index=dates)
    regimes = pd.Series(["Bull"] * 60 + ["Sideways"] * 60, index=dates)

    recs = [
        {"ticker": "RELIANCE.NS", "date": "2025-01-02", "recommendation": "BUY"},
        {"ticker": "RELIANCE.NS", "date": "2025-02-03", "recommendation": "HOLD"},
        {"ticker": "RELIANCE.NS", "date": "2025-03-03", "recommendation": "BUY"},
    ]

    result = evaluate_recommendation_history(
        recommendations=recs,
        stock_prices={"RELIANCE.NS": stock_a},
        benchmark_prices=nifty,
        regime_series=regimes,
        tx_cost_bps=15.0,
    )
    assert result["evaluated_count"] == 3
    assert result["transition_count"] == 2
    assert result["horizons"]["1d"]["count"] == 3
    assert result["horizons"]["20d"]["avg_raw_return_pct"] > 0
    assert result["horizons"]["20d"]["avg_excess_vs_nifty_pct"] > 0
    assert result["horizons"]["20d"]["hit_rate_pct"] == 100.0
    assert result["by_regime"]
