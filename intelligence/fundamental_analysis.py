"""
Deterministic fundamental indicator extraction & scoring.

Strictly reports unavailable metrics as None (never fabricated). Scores only
the indicators that are actually present and records data coverage so
confidence adjusts transparently when data is sparse.
"""

from __future__ import annotations

from typing import Dict, List, Optional


def _safe_num(info: dict, key: str, scale: float = 1.0) -> Optional[float]:
    val = info.get(key)
    if val is None:
        return None
    try:
        f = float(val)
        if f != f:  # NaN check
            return None
        return round(f * scale, 2)
    except (TypeError, ValueError):
        return None


def extract_fundamentals(info: dict) -> Dict:
    """
    Extract available fundamental ratios from yfinance Ticker.info.
    All missing fields are explicitly None.
    """
    if not info:
        return {
            "pe_ratio": None,
            "pb_ratio": None,
            "eps": None,
            "revenue_growth_pct": None,
            "profit_growth_pct": None,
            "roe_pct": None,
            "roce_pct": None,  # Typically unavailable from yfinance free tier
            "debt_to_equity": None,
            "dividend_yield_pct": None,
            "operating_margin_pct": None,
            "market_cap": None,
            "fundamental_score": 50.0,
            "fundamental_outlook": "Insufficient Data",
            "data_coverage_pct": 0.0,
            "notes": ["Fundamental data unavailable from provider."],
        }

    pe = _safe_num(info, "trailingPE") or _safe_num(info, "forwardPE")
    pb = _safe_num(info, "priceToBook")
    eps = _safe_num(info, "trailingEps")
    rev_growth = _safe_num(info, "revenueGrowth", 100.0)
    profit_growth = _safe_num(info, "earningsGrowth", 100.0)
    roe = _safe_num(info, "returnOnEquity", 100.0)
    roce = None  # Explicitly unavailable from yfinance standard summary payload
    dte = _safe_num(info, "debtToEquity")
    div_yield_raw = _safe_num(info, "dividendYield")
    # yfinance sometimes reports dividendYield as 0.015 (1.5%) or 1.5 depending on version
    div_yield = None
    if div_yield_raw is not None:
        div_yield = round(div_yield_raw * 100.0, 2) if div_yield_raw < 0.25 else round(div_yield_raw, 2)
    op_margin = _safe_num(info, "operatingMargins", 100.0)
    market_cap = _safe_num(info, "marketCap")

    metrics_present = [
        m is not None
        for m in [pe, pb, eps, rev_growth, profit_growth, roe, dte, div_yield, op_margin]
    ]
    coverage_pct = round((sum(metrics_present) / len(metrics_present)) * 100.0, 1)

    # Deterministic scoring over available metrics (normalized around 50)
    points = 0.0
    max_points = 0.0
    notes: List[str] = []

    if pe is not None and pe > 0:
        max_points += 20
        if pe <= 18:
            points += 18
            notes.append(f"Attractive P/E ({pe}x)")
        elif pe <= 30:
            points += 13
            notes.append(f"Reasonable P/E ({pe}x)")
        elif pe <= 45:
            points += 8
            notes.append(f"Elevated P/E ({pe}x)")
        else:
            points += 3
            notes.append(f"Rich valuation P/E ({pe}x)")

    if pb is not None and pb > 0:
        max_points += 10
        if pb <= 3.0:
            points += 9
        elif pb <= 6.0:
            points += 6
        else:
            points += 3

    if roe is not None:
        max_points += 20
        if roe >= 18:
            points += 19
            notes.append(f"Strong ROE ({roe}%)")
        elif roe >= 12:
            points += 13
            notes.append(f"Solid ROE ({roe}%)")
        elif roe >= 6:
            points += 8
        else:
            points += 3
            notes.append(f"Weak ROE ({roe}%)")

    if rev_growth is not None:
        max_points += 15
        if rev_growth >= 15:
            points += 14
            notes.append(f"Healthy revenue growth ({rev_growth}%)")
        elif rev_growth >= 5:
            points += 10
        elif rev_growth >= 0:
            points += 6
        else:
            points += 2
            notes.append(f"Contracting revenue ({rev_growth}%)")

    if profit_growth is not None:
        max_points += 15
        if profit_growth >= 15:
            points += 14
            notes.append(f"Strong earnings growth ({profit_growth}%)")
        elif profit_growth >= 5:
            points += 10
        elif profit_growth >= 0:
            points += 6
        else:
            points += 2
            notes.append(f"Declining earnings ({profit_growth}%)")

    if op_margin is not None:
        max_points += 10
        if op_margin >= 20:
            points += 9
        elif op_margin >= 10:
            points += 6
        elif op_margin >= 0:
            points += 4
        else:
            points += 1

    if dte is not None:
        max_points += 10
        # yfinance returns debtToEquity as percentage (e.g., 45.0 = 0.45x)
        ratio = dte / 100.0 if dte > 10 else dte
        if ratio <= 0.5:
            points += 9
            notes.append(f"Conservative leverage (D/E ~{round(ratio, 2)}x)")
        elif ratio <= 1.2:
            points += 6
        elif ratio <= 2.5:
            points += 3
            notes.append(f"Elevated leverage (D/E ~{round(ratio, 2)}x)")
        else:
            points += 1
            notes.append(f"High debt burden (D/E ~{round(ratio, 2)}x)")

    if max_points > 0:
        score = round((points / max_points) * 100.0, 2)
    else:
        score = 50.0

    if coverage_pct < 25:
        outlook = "Insufficient Data"
    elif score >= 70:
        outlook = "Strong"
    elif score >= 56:
        outlook = "Positive"
    elif score <= 34:
        outlook = "Weak"
    elif score <= 44:
        outlook = "Cautious"
    else:
        outlook = "Moderate"

    return {
        "pe_ratio": pe,
        "pb_ratio": pb,
        "eps": eps,
        "revenue_growth_pct": rev_growth,
        "profit_growth_pct": profit_growth,
        "roe_pct": roe,
        "roce_pct": roce,
        "debt_to_equity": dte,
        "dividend_yield_pct": div_yield,
        "operating_margin_pct": op_margin,
        "market_cap": market_cap,
        "fundamental_score": score,
        "fundamental_outlook": outlook,
        "data_coverage_pct": coverage_pct,
        "notes": notes,
    }
