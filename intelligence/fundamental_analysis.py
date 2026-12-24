"""
Deterministic, sector-aware fundamental indicator extraction & scoring.

Key guarantees (v3.0):
- Never fabricates unavailable metrics (all missing fields remain None).
- Uses sector-specific scoring profiles (Banks, IT, FMCG, Automobile, Energy,
  and General) so e.g. Banks are not penalized for high D/E ratios.
- data_coverage_pct reflects ONLY the indicators actually used in scoring.
- Returns fundamental_score=None when zero scored indicators are available
  (never imputes a fake neutral 50.0).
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


def _score_metric(value: Optional[float], buckets: List[tuple[float, float]]) -> Optional[float]:
    """Return score (0..100) from ascending threshold buckets [(min_val, score)], or None."""
    if value is None:
        return None
    for min_val, pts in buckets:
        if value >= min_val:
            return pts
    return buckets[-1][1] if buckets else None


# Sector profile metric definitions: (metric_key, weight)
SECTOR_PROFILES: Dict[str, List[tuple[str, float]]] = {
    "Banking & Financial Services": [
        ("roe_pct", 0.20),
        ("roa_pct", 0.15),
        ("pb_ratio", 0.15),
        ("nim_pct", 0.15),
        ("gnpa_pct", 0.12),
        ("nnpa_pct", 0.08),
        ("casa_pct", 0.08),
        ("car_pct", 0.07),
    ],
    "IT": [
        ("revenue_growth_pct", 0.22),
        ("operating_margin_pct", 0.22),
        ("roe_pct", 0.18),
        ("profit_growth_pct", 0.16),
        ("pe_ratio", 0.10),
        ("deal_wins_usd_m", 0.06),
        ("utilisation_pct", 0.06),
    ],
    "FMCG": [
        ("operating_margin_pct", 0.22),
        ("roe_pct", 0.20),
        ("revenue_growth_pct", 0.18),
        ("profit_growth_pct", 0.14),
        ("pe_ratio", 0.10),
        ("volume_growth_pct", 0.10),
        ("market_share_pct", 0.06),
    ],
    "Automobile": [
        ("revenue_growth_pct", 0.22),
        ("operating_margin_pct", 0.22),
        ("profit_growth_pct", 0.16),
        ("debt_to_equity", 0.12),
        ("pe_ratio", 0.12),
        ("inventory_days", 0.08),
        ("market_share_pct", 0.08),
    ],
    "Energy": [
        ("debt_to_equity", 0.22),
        ("operating_margin_pct", 0.18),
        ("free_cash_flow", 0.18),
        ("revenue_growth_pct", 0.14),
        ("pe_ratio", 0.12),
        ("refining_margin", 0.08),
        ("capex", 0.08),
    ],
    "Default": [
        ("pe_ratio", 0.20),
        ("pb_ratio", 0.12),
        ("roe_pct", 0.22),
        ("revenue_growth_pct", 0.16),
        ("profit_growth_pct", 0.15),
        ("operating_margin_pct", 0.08),
        ("debt_to_equity", 0.07),
    ],
}


def _individual_metric_score(key: str, val: Optional[float]) -> Optional[float]:
    if val is None:
        return None
    if key == "pe_ratio":
        if val <= 0:
            return None
        return 90.0 if val <= 18 else (68.0 if val <= 30 else (42.0 if val <= 45 else 20.0))
    if key == "pb_ratio":
        if val <= 0:
            return None
        return 88.0 if val <= 3.0 else (62.0 if val <= 6.0 else 30.0)
    if key == "roe_pct":
        return _score_metric(val, [(18.0, 92.0), (12.0, 68.0), (6.0, 42.0), (-999.0, 18.0)])
    if key == "roa_pct":
        return _score_metric(val, [(1.5, 92.0), (1.0, 72.0), (0.5, 45.0), (-999.0, 20.0)])
    if key == "revenue_growth_pct":
        return _score_metric(val, [(15.0, 92.0), (5.0, 68.0), (0.0, 44.0), (-999.0, 18.0)])
    if key == "profit_growth_pct":
        return _score_metric(val, [(15.0, 92.0), (5.0, 68.0), (0.0, 44.0), (-999.0, 18.0)])
    if key == "operating_margin_pct":
        return _score_metric(val, [(20.0, 90.0), (10.0, 64.0), (0.0, 40.0), (-999.0, 15.0)])
    if key == "debt_to_equity":
        ratio = val / 100.0 if val > 10 else val
        return 90.0 if ratio <= 0.5 else (64.0 if ratio <= 1.2 else (34.0 if ratio <= 2.5 else 15.0))
    if key == "free_cash_flow":
        return 80.0 if val > 0 else 25.0
    if key == "gnpa_pct":
        return 92.0 if val <= 2.0 else (68.0 if val <= 4.0 else (38.0 if val <= 7.0 else 15.0))
    if key == "nnpa_pct":
        return 92.0 if val <= 0.7 else (68.0 if val <= 1.5 else 25.0)
    if key == "nim_pct":
        return _score_metric(val, [(4.0, 92.0), (3.0, 68.0), (2.0, 42.0), (0.0, 20.0)])
    if key == "casa_pct":
        return _score_metric(val, [(45.0, 90.0), (35.0, 68.0), (0.0, 40.0)])
    if key == "car_pct":
        return _score_metric(val, [(15.0, 92.0), (12.0, 68.0), (0.0, 25.0)])
    if key == "volume_growth_pct":
        return _score_metric(val, [(8.0, 90.0), (3.0, 65.0), (0.0, 42.0), (-999.0, 20.0)])
    if key == "utilisation_pct":
        return _score_metric(val, [(83.0, 90.0), (78.0, 65.0), (0.0, 35.0)])
    if key == "inventory_days":
        return 88.0 if val <= 35 else (62.0 if val <= 65 else 30.0)
    return None


def extract_fundamentals(info: dict, sector: str = "Default", extra_metrics: Optional[Dict] = None) -> Dict:
    """
    Extract available fundamental ratios from yfinance Ticker.info plus any
    verified supplementary disclosures in extra_metrics.

    Missing values remain explicitly None. data_coverage_pct counts ONLY
    indicators included in the sector's scoring profile.
    """
    profile_key = sector if sector in SECTOR_PROFILES else "Default"
    profile = SECTOR_PROFILES[profile_key]
    extra = extra_metrics or {}

    raw_metrics: Dict[str, Optional[float]] = {
        "pe_ratio": (_safe_num(info, "trailingPE") or _safe_num(info, "forwardPE")) if info else None,
        "pb_ratio": _safe_num(info, "priceToBook") if info else None,
        "eps": _safe_num(info, "trailingEps") if info else None,
        "revenue_growth_pct": _safe_num(info, "revenueGrowth", 100.0) if info else None,
        "profit_growth_pct": _safe_num(info, "earningsGrowth", 100.0) if info else None,
        "roe_pct": _safe_num(info, "returnOnEquity", 100.0) if info else None,
        "roa_pct": _safe_num(info, "returnOnAssets", 100.0) if info else None,
        "roce_pct": None,
        "debt_to_equity": _safe_num(info, "debtToEquity") if info else None,
        "dividend_yield_pct": None,
        "operating_margin_pct": _safe_num(info, "operatingMargins", 100.0) if info else None,
        "free_cash_flow": _safe_num(info, "freeCashflow") if info else None,
        "operating_cash_flow": _safe_num(info, "operatingCashflow") if info else None,
        "market_cap": _safe_num(info, "marketCap") if info else None,
        # Sector-specific fields populated only from verified disclosures / extra_metrics
        "nim_pct": extra.get("nim_pct"),
        "gnpa_pct": extra.get("gnpa_pct"),
        "nnpa_pct": extra.get("nnpa_pct"),
        "casa_pct": extra.get("casa_pct"),
        "car_pct": extra.get("car_pct"),
        "deal_wins_usd_m": extra.get("deal_wins_usd_m"),
        "utilisation_pct": extra.get("utilisation_pct"),
        "volume_growth_pct": extra.get("volume_growth_pct"),
        "market_share_pct": extra.get("market_share_pct"),
        "inventory_days": extra.get("inventory_days"),
        "refining_margin": extra.get("refining_margin"),
        "capex": extra.get("capex"),
    }

    if info:
        dy_raw = _safe_num(info, "dividendYield")
        if dy_raw is not None:
            raw_metrics["dividend_yield_pct"] = round(dy_raw * 100.0, 2) if dy_raw < 0.25 else round(dy_raw, 2)

    weighted_sum = 0.0
    used_weight = 0.0
    scored_present = 0
    notes: List[str] = []

    for metric_key, weight in profile:
        val = raw_metrics.get(metric_key)
        m_score = _individual_metric_score(metric_key, val)
        if m_score is not None:
            weighted_sum += m_score * weight
            used_weight += weight
            scored_present += 1
            if m_score >= 80:
                notes.append(f"Strong {metric_key} ({val})")
            elif m_score <= 35:
                notes.append(f"Weak {metric_key} ({val})")

    coverage_pct = round((scored_present / len(profile)) * 100.0, 1) if profile else 0.0

    if used_weight > 0:
        score: Optional[float] = round(weighted_sum / used_weight, 2)
    else:
        score = None
        notes.append("Fundamental data unavailable from provider.")

    if score is None or coverage_pct < 25.0:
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
        **raw_metrics,
        "sector_profile": profile_key,
        "scored_metrics_count": scored_present,
        "profile_metrics_count": len(profile),
        "fundamental_score": score,
        "fundamental_outlook": outlook,
        "data_coverage_pct": coverage_pct,
        "notes": notes,
    }
