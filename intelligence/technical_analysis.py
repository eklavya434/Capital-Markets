"""
Deterministic technical indicator calculations & scoring.

Computes RSI(14), MACD (12/26/9), SMA 20/50/200, relative volume, and
basic rolling support/resistance levels strictly from real price series.
Missing values are returned explicitly as None.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd


def _round_or_none(val) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if np.isnan(f) or np.isinf(f):
            return None
        return round(f, 2)
    except (TypeError, ValueError):
        return None


def compute_rsi(prices: pd.Series, window: int = 14) -> pd.Series:
    """Wilder's RSI using exponential moving averages."""
    delta = prices.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1 / window, min_periods=window).mean()
    avg_loss = loss.ewm(alpha=1 / window, min_periods=window).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    # If avg_loss is 0 and avg_gain > 0 -> RSI is 100
    rsi = rsi.where(~((avg_loss == 0) & (avg_gain > 0)), 100.0)
    rsi = rsi.where(~((avg_loss == 0) & (avg_gain == 0)), 50.0)
    return rsi


def compute_macd(prices: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    ema_fast = prices.ewm(span=fast, adjust=False).mean()
    ema_slow = prices.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def compute_technicals(df: pd.DataFrame) -> Dict:
    """Compute technical indicators from an OHLCV DataFrame containing at least Close."""
    if df is None or df.empty or "Close" not in df.columns:
        return {
            "rsi_14": None,
            "macd": None,
            "macd_signal": None,
            "macd_histogram": None,
            "sma_20": None,
            "sma_50": None,
            "sma_200": None,
            "relative_volume": None,
            "support_20d": None,
            "resistance_20d": None,
            "technical_score": 50.0,
            "technical_outlook": "Neutral",
            "signals": ["Insufficient price history for technical indicators."],
        }

    closes = pd.to_numeric(df["Close"], errors="coerce").dropna()
    if len(closes) < 20:
        return {
            "rsi_14": None,
            "macd": None,
            "macd_signal": None,
            "macd_histogram": None,
            "sma_20": None,
            "sma_50": None,
            "sma_200": None,
            "relative_volume": None,
            "support_20d": None,
            "resistance_20d": None,
            "technical_score": 50.0,
            "technical_outlook": "Neutral",
            "signals": ["Insufficient price history (<20 trading days)."],
        }

    latest_price = float(closes.iloc[-1])
    rsi_series = compute_rsi(closes, 14)
    rsi_14 = _round_or_none(rsi_series.iloc[-1])

    macd_line, sig_line, hist = compute_macd(closes)
    macd_val = _round_or_none(macd_line.iloc[-1]) if len(closes) >= 26 else None
    macd_sig = _round_or_none(sig_line.iloc[-1]) if len(closes) >= 35 else None
    macd_hist = _round_or_none(hist.iloc[-1]) if len(closes) >= 35 else None

    sma_20 = _round_or_none(closes.rolling(20).mean().iloc[-1]) if len(closes) >= 20 else None
    sma_50 = _round_or_none(closes.rolling(50).mean().iloc[-1]) if len(closes) >= 50 else None
    sma_200 = _round_or_none(closes.rolling(200).mean().iloc[-1]) if len(closes) >= 200 else None

    rel_vol = None
    if "Volume" in df.columns:
        vols = pd.to_numeric(df["Volume"], errors="coerce").dropna()
        if len(vols) >= 20:
            avg_vol_20 = float(vols.tail(20).mean())
            if avg_vol_20 > 0:
                rel_vol = _round_or_none(float(vols.iloc[-1]) / avg_vol_20)

    # Simple 20-day rolling support/resistance
    low_src = pd.to_numeric(df["Low"], errors="coerce").dropna() if "Low" in df.columns else closes
    high_src = pd.to_numeric(df["High"], errors="coerce").dropna() if "High" in df.columns else closes
    support_20d = _round_or_none(low_src.tail(20).min())
    resistance_20d = _round_or_none(high_src.tail(20).max())

    # Deterministic technical score (0..100, neutral = 50)
    score = 50.0
    signals: List[str] = []

    if sma_20 is not None:
        if latest_price > sma_20:
            score += 7
            signals.append(f"Price above 20-DMA ({sma_20})")
        else:
            score -= 7
            signals.append(f"Price below 20-DMA ({sma_20})")

    if sma_50 is not None:
        if latest_price > sma_50:
            score += 9
            signals.append(f"Price above 50-DMA ({sma_50})")
        else:
            score -= 9
            signals.append(f"Price below 50-DMA ({sma_50})")

    if sma_200 is not None:
        if latest_price > sma_200:
            score += 12
            signals.append(f"Long-term uptrend: above 200-DMA ({sma_200})")
        else:
            score -= 12
            signals.append(f"Long-term weakness: below 200-DMA ({sma_200})")

    if sma_50 is not None and sma_200 is not None:
        if sma_50 > sma_200:
            score += 8
            signals.append("Golden cross alignment (50-DMA > 200-DMA)")
        else:
            score -= 8
            signals.append("Death cross alignment (50-DMA < 200-DMA)")

    if rsi_14 is not None:
        if 45 <= rsi_14 <= 65:
            score += 6
            signals.append(f"Constructive RSI(14) at {rsi_14}")
        elif rsi_14 > 75:
            score -= 5
            signals.append(f"Overbought RSI(14) at {rsi_14}")
        elif rsi_14 < 30:
            score -= 3
            signals.append(f"Oversold RSI(14) at {rsi_14} (watch for reversal)")
        elif rsi_14 < 45:
            score -= 5
            signals.append(f"Weak momentum RSI(14) at {rsi_14}")

    if macd_hist is not None:
        if macd_hist > 0:
            score += 8
            signals.append("MACD histogram positive (bullish momentum)")
        else:
            score -= 8
            signals.append("MACD histogram negative (bearish momentum)")

    score = max(0.0, min(100.0, round(score, 2)))
    if score >= 68:
        outlook = "Bullish"
    elif score >= 56:
        outlook = "Constructive"
    elif score <= 34:
        outlook = "Bearish"
    elif score <= 44:
        outlook = "Weak"
    else:
        outlook = "Neutral"

    return {
        "rsi_14": rsi_14,
        "macd": macd_val,
        "macd_signal": macd_sig,
        "macd_histogram": macd_hist,
        "sma_20": sma_20,
        "sma_50": sma_50,
        "sma_200": sma_200,
        "relative_volume": rel_vol,
        "support_20d": support_20d,
        "resistance_20d": resistance_20d,
        "technical_score": score,
        "technical_outlook": outlook,
        "signals": signals,
    }
