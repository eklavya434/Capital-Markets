"""
Point-in-Time Historical Recommendation Evaluation & Backtesting Engine (v3.0).

Evaluates recommendation signals without look-ahead bias:
- Subsequent 1, 5, 20, and 60 trading-day forward returns.
- Excess return (alpha) vs Nifty 50 benchmark over matching windows.
- Maximum drawdown, annualized Sharpe ratio, hit rate.
- Portfolio turnover & configurable transaction costs (bps per leg).
- Recommendation change/transition counts.
- Performance broken down by market regime label.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional

import numpy as np
import pandas as pd


FORWARD_HORIZONS = (1, 5, 20, 60)

SIGNAL_DIRECTION = {
    "STRONG BUY": 1,
    "BUY": 1,
    "HOLD": 0,
    "WATCH": 0,
    "INSUFFICIENT_DATA": 0,
    "REDUCE": -1,
    "SELL": -1,
}


def compute_max_drawdown(returns: pd.Series) -> float:
    """Compute max peak-to-trough drawdown from a periodic return series."""
    if returns is None or len(returns) == 0:
        return 0.0
    equity = (1.0 + returns.fillna(0.0)).cumprod()
    peak = equity.cummax()
    dd = (equity - peak) / peak.replace(0, np.nan)
    min_dd = float(dd.min()) if not dd.empty else 0.0
    return round(min_dd * 100.0, 2)


def compute_sharpe(returns: pd.Series, periods_per_year: int = 252) -> Optional[float]:
    if returns is None or len(returns) < 2:
        return None
    std = float(returns.std(ddof=1))
    if std <= 0 or math.isnan(std):
        return None
    mean = float(returns.mean())
    return round((mean / std) * math.sqrt(periods_per_year), 3)


def evaluate_recommendation_history(
    recommendations: List[Dict],
    stock_prices: Dict[str, pd.Series],
    benchmark_prices: pd.Series,
    regime_series: Optional[pd.Series] = None,
    tx_cost_bps: float = 15.0,
) -> Dict:
    """
    Evaluate a list of point-in-time recommendation dicts:
      {"ticker": "RELIANCE.NS", "date": "2024-01-05", "recommendation": "BUY"}

    Strictly uses prices strictly ON or AFTER the recommendation date for entry,
    and t + h trading days for forward exit — zero look-ahead bias.
    """
    if not recommendations or benchmark_prices is None or benchmark_prices.empty:
        return {
            "evaluated_count": 0,
            "horizons": {},
            "transition_count": 0,
            "estimated_turnover": 0.0,
            "tx_cost_bps": tx_cost_bps,
            "by_regime": {},
            "disclaimer": "Historical evaluation is informational only and does not guarantee future returns.",
        }

    bench = benchmark_prices.sort_index()
    bench_dates = bench.index

    recs_sorted = sorted(recommendations, key=lambda r: (r["ticker"], r["date"]))
    prev_rec_by_ticker: Dict[str, str] = {}
    transitions = 0

    horizon_records: Dict[int, List[Dict]] = {h: [] for h in FORWARD_HORIZONS}
    regime_records: Dict[str, List[float]] = {}

    for rec in recs_sorted:
        ticker = rec["ticker"]
        rec_label = rec["recommendation"]
        rec_dt = pd.Timestamp(rec["date"])
        if rec_dt.tzinfo is not None:
            rec_dt = rec_dt.tz_convert(None)

        prev_label = prev_rec_by_ticker.get(ticker)
        if prev_label is not None and prev_label != rec_label:
            transitions += 1
        prev_rec_by_ticker[ticker] = rec_label

        direction = SIGNAL_DIRECTION.get(rec_label, 0)
        prices = stock_prices.get(ticker)
        if prices is None or prices.empty:
            continue
        p_sorted = prices.sort_index()
        if p_sorted.index.tz is not None:
            p_sorted.index = p_sorted.index.tz_convert(None)

        # Entry at first trading bar on or after recommendation date
        entry_idx = p_sorted.index.searchsorted(rec_dt)
        if entry_idx >= len(p_sorted):
            continue
        entry_price = float(p_sorted.iloc[entry_idx])
        if entry_price <= 0:
            continue

        b_dates = bench_dates.tz_convert(None) if bench_dates.tz is not None else bench_dates
        b_entry_idx = b_dates.searchsorted(rec_dt)

        regime_label = "Unknown"
        if regime_series is not None and not regime_series.empty:
            r_idx = regime_series.index.searchsorted(rec_dt, side="right") - 1
            if 0 <= r_idx < len(regime_series):
                regime_label = str(regime_series.iloc[r_idx])

        for h in FORWARD_HORIZONS:
            exit_idx = entry_idx + h
            if exit_idx >= len(p_sorted):
                continue
            exit_price = float(p_sorted.iloc[exit_idx])
            raw_ret = (exit_price - entry_price) / entry_price
            net_ret = raw_ret - (2.0 * tx_cost_bps / 10000.0 if direction != 0 else 0.0)

            bench_ret = None
            if b_entry_idx + h < len(bench):
                b0 = float(bench.iloc[b_entry_idx])
                b1 = float(bench.iloc[b_entry_idx + h])
                if b0 > 0:
                    bench_ret = (b1 - b0) / b0

            excess_ret = (raw_ret - bench_ret) if bench_ret is not None else None
            hit = None
            if direction == 1:
                hit = raw_ret > 0
            elif direction == -1:
                hit = raw_ret < 0

            horizon_records[h].append(
                {
                    "ticker": ticker,
                    "recommendation": rec_label,
                    "direction": direction,
                    "raw_ret": raw_ret,
                    "net_ret": net_ret,
                    "bench_ret": bench_ret,
                    "excess_ret": excess_ret,
                    "hit": hit,
                    "regime": regime_label,
                }
            )
            if h == 20 and direction != 0:
                regime_records.setdefault(regime_label, []).append(net_ret * direction * 100.0)

    horizons_summary: Dict[str, Dict] = {}
    for h, items in horizon_records.items():
        if not items:
            horizons_summary[f"{h}d"] = {"count": 0}
            continue
        raw_s = pd.Series([i["raw_ret"] for i in items])
        net_s = pd.Series([i["net_ret"] for i in items])
        excess_vals = [i["excess_ret"] for i in items if i["excess_ret"] is not None]
        hit_vals = [i["hit"] for i in items if i["hit"] is not None]
        periods_per_year = max(1, int(round(252 / h)))
        horizons_summary[f"{h}d"] = {
            "count": len(items),
            "avg_raw_return_pct": round(float(raw_s.mean()) * 100.0, 2),
            "avg_net_return_pct": round(float(net_s.mean()) * 100.0, 2),
            "avg_excess_vs_nifty_pct": round(float(np.mean(excess_vals)) * 100.0, 2) if excess_vals else None,
            "hit_rate_pct": round((sum(hit_vals) / len(hit_vals)) * 100.0, 1) if hit_vals else None,
            "max_drawdown_pct": compute_max_drawdown(net_s),
            "sharpe": compute_sharpe(net_s, periods_per_year=periods_per_year),
        }

    by_regime = {
        reg: {
            "count": len(vals),
            "avg_strategy_return_20d_pct": round(float(np.mean(vals)), 2),
        }
        for reg, vals in regime_records.items()
    }

    turnover = round(transitions / max(1, len(recs_sorted)), 3)
    return {
        "evaluated_count": len(recs_sorted),
        "horizons": horizons_summary,
        "transition_count": transitions,
        "estimated_turnover": turnover,
        "tx_cost_bps": tx_cost_bps,
        "by_regime": by_regime,
        "disclaimer": "Historical evaluation is informational only and does not guarantee future returns.",
    }
