"""
Explainable Investment Decision-Support Engine for Nifty 50 stocks.

Combines deterministic Python scoring across 4 configurable pillars:
- News Intelligence:       30% (mapped from [-100, +100] -> [0, 100])
- Fundamental Analysis:    30% (0..100 over available ratios)
- Technical Analysis:      20% (0..100 from RSI, MACD, SMAs)
- Market & Sector Context: 20% (0..100 from Nifty 50 + sector trend)

Includes hard risk overrides for credible material negative events
(fraud allegations, regulatory restrictions, debt defaults, severe governance
concerns). Recommendations are never driven solely by news sentiment or
technical indicators.

All recommendations are stored as append-only historical records.
"""

from __future__ import annotations

import hashlib
import json
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from intelligence.ai_news_analyzer import generate_llm_text
from intelligence.config import InvestmentWeightConfig, get_config
from intelligence.database import (
    Company,
    InvestmentRecommendation,
    StockMetric,
    _json_dumps,
    _json_loads,
    utcnow,
)
from intelligence.market_data import get_latest_metric
from intelligence.sentiment_engine import get_company_news_impact


def _classify_score(score: float, cfg: InvestmentWeightConfig) -> str:
    if score >= cfg.strong_buy_min:
        return "STRONG BUY"
    if score >= cfg.buy_min:
        return "BUY"
    if score >= cfg.hold_min:
        return "HOLD"
    if score >= cfg.watch_min:
        return "WATCH"
    if score >= cfg.reduce_min:
        return "REDUCE"
    return "SELL"


def compute_market_sector_score(nifty_daily_pct: Optional[float], nifty_monthly_pct: Optional[float], sector_avg_news: float = 0.0) -> float:
    """Compute a 0..100 market & sector condition score from real benchmark data."""
    score = 50.0
    if nifty_monthly_pct is not None:
        score += max(-18.0, min(18.0, nifty_monthly_pct * 2.0))
    if nifty_daily_pct is not None:
        score += max(-8.0, min(8.0, nifty_daily_pct * 3.0))
    score += max(-15.0, min(15.0, sector_avg_news * 0.25))
    return round(max(0.0, min(100.0, score)), 2)


def evaluate_investment_score(
    company_name: str,
    nse_symbol: str,
    news_impact: Dict,
    technical_data: Dict,
    fundamental_data: Dict,
    market_score: float = 50.0,
    weight_cfg: Optional[InvestmentWeightConfig] = None,
    use_llm_explanation: bool = True,
) -> Dict:
    """
    Pure, deterministic scoring function suitable for unit testing and
    point-in-time backtesting (set use_llm_explanation=False for backtests).
    """
    cfg = weight_cfg or get_config().investment_weights
    w = cfg.normalized()

    news_raw = float(news_impact.get("news_impact_score", 0.0))  # -100..+100
    news_score = round(max(0.0, min(100.0, (news_raw + 100.0) / 2.0)), 2)
    fundamental_score = round(max(0.0, min(100.0, float(fundamental_data.get("fundamental_score", 50.0)))), 2)
    technical_score = round(max(0.0, min(100.0, float(technical_data.get("technical_score", 50.0)))), 2)
    mkt_score = round(max(0.0, min(100.0, float(market_score))), 2)

    overall_score = round(
        w["news"] * news_score
        + w["fundamental"] * fundamental_score
        + w["technical"] * technical_score
        + w["market_sector"] * mkt_score,
        2,
    )

    rec = _classify_score(overall_score, cfg)
    override_applied = False
    override_reason: Optional[str] = None

    # Risk override: credible material negative event forces defensive classification
    if news_impact.get("material_negative_risk"):
        override_applied = True
        override_reason = news_impact.get("material_negative_reason") or "Credible material negative event detected"
        if rec in ("STRONG BUY", "BUY", "HOLD", "WATCH"):
            rec = "REDUCE" if overall_score >= 45.0 else "SELL"
        overall_score = min(overall_score, 39.0)

    # Guardrail: never issue STRONG BUY without reasonable fundamental coverage
    fund_coverage = float(fundamental_data.get("data_coverage_pct", 0.0))
    if rec == "STRONG BUY" and (fund_coverage < 35.0 or fundamental_score < 58.0):
        rec = "BUY"
    if rec == "BUY" and news_impact.get("article_count", 0) == 0 and fund_coverage < 25.0:
        rec = "WATCH"

    # Confidence reflects data availability across news, fundamentals, and technicals
    news_conf = min(1.0, news_impact.get("article_count", 0) / 5.0) * float(news_impact.get("avg_credibility", 0.5) or 0.5)
    fund_conf = fund_coverage / 100.0
    tech_conf = 1.0 if technical_data.get("sma_50") is not None else 0.4
    confidence = round(max(0.20, min(0.95, 0.35 * news_conf + 0.40 * fund_conf + 0.25 * tech_conf)), 3)

    # Explainable factor lists
    positive_factors: List[str] = []
    negative_factors: List[str] = []
    risk_factors: List[str] = []

    if news_raw >= 12:
        positive_factors.append(f"Positive verified news sentiment (impact score: +{news_raw})")
    elif news_raw <= -12:
        negative_factors.append(f"Negative verified news sentiment (impact score: {news_raw})")

    for note in fundamental_data.get("notes", [])[:4]:
        if any(k in note.lower() for k in ("weak", "declining", "contracting", "high debt", "elevated leverage", "rich valuation")):
            negative_factors.append(note)
        else:
            positive_factors.append(note)

    for sig in technical_data.get("signals", [])[:4]:
        if any(k in sig.lower() for k in ("below", "death cross", "bearish", "overbought", "weak momentum")):
            negative_factors.append(sig)
        elif any(k in sig.lower() for k in ("above", "golden cross", "bullish", "constructive")):
            positive_factors.append(sig)

    if override_applied and override_reason:
        risk_factors.append(f"Material Risk Override: {override_reason}")
    if fund_coverage < 50:
        risk_factors.append(f"Limited fundamental data coverage ({fund_coverage}% of tracked ratios available).")
    if news_impact.get("article_count", 0) == 0:
        risk_factors.append("No recent verified news articles in lookback window.")
    if technical_data.get("rsi_14") is not None and technical_data["rsi_14"] > 75:
        risk_factors.append(f"Short-term overbought risk (RSI-14 at {technical_data['rsi_14']}).")
    if not risk_factors:
        risk_factors.append("Standard equity market volatility and sector/macro sensitivity apply.")

    invalidation_conditions = [
        "Sharp earnings miss, margin contraction, or adverse management commentary in upcoming results.",
        "Credible regulatory penalty, litigation, or corporate governance disclosure.",
        "Decisive breakdown below 200-DMA or deteriorating Nifty 50 macro regime.",
    ]

    # Build deterministic explanation first, optionally polished by Gemini
    explanation = (
        f"{company_name} ({nse_symbol}) is classified as {rec} with an overall score of "
        f"{overall_score}/100 (News: {news_score}, Fundamentals: {fundamental_score}, "
        f"Technicals: {technical_score}, Market/Sector: {mkt_score}; confidence: {round(confidence * 100)}%)."
    )
    if override_applied and override_reason:
        explanation += f" Risk override triggered due to: {override_reason}."

    if use_llm_explanation:
        prompt = (
            f"Write a concise 2-3 sentence investment research rationale strictly using ONLY these verified metrics.\n"
            f"Company: {company_name} ({nse_symbol})\n"
            f"Classification: {rec} | Overall Score: {overall_score}/100 | Confidence: {round(confidence * 100)}%\n"
            f"Scores -> News: {news_score}, Fundamentals: {fundamental_score}, Technicals: {technical_score}, Market/Sector: {mkt_score}\n"
            f"Positive factors: {positive_factors}\n"
            f"Negative factors: {negative_factors}\n"
            f"Risks: {risk_factors}\n"
            f"Override: {override_reason or 'None'}\n"
            "Do NOT invent any prices, earnings figures, or guarantees. Note key uncertainty."
        )
        llm_text = generate_llm_text(prompt)
        if llm_text:
            explanation = llm_text

    return {
        "recommendation": rec,
        "overall_score": overall_score,
        "news_score": news_score,
        "fundamental_score": fundamental_score,
        "technical_score": technical_score,
        "market_score": mkt_score,
        "confidence": confidence,
        "risk_override_applied": override_applied,
        "override_reason": override_reason,
        "explanation": explanation,
        "positive_factors": positive_factors,
        "negative_factors": negative_factors,
        "risk_factors": risk_factors,
        "invalidation_conditions": invalidation_conditions,
        "source_urls": news_impact.get("source_urls", []),
    }


def _build_data_hash(news_impact: Dict, metric: Optional[StockMetric], market_score: float) -> str:
    payload = {
        "news_score": news_impact.get("news_impact_score"),
        "article_count": news_impact.get("article_count"),
        "override": news_impact.get("material_negative_reason"),
        "price": metric.price if metric else None,
        "market_score": market_score,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def generate_and_store_recommendation(
    session: Session,
    company: Company,
    nifty_snapshot: Dict,
    sector_avg_news: float = 0.0,
    use_llm_explanation: bool = False,
) -> InvestmentRecommendation:
    """
    Generate an explainable recommendation for a company and append to history
    ONLY when underlying data has changed (data_hash check).
    """
    news_impact = get_company_news_impact(session, company.company_id)
    metric = get_latest_metric(session, company.company_id)
    tech = _json_loads(metric.technical_indicators_json, {}) if metric else {}
    fund = _json_loads(metric.fundamental_indicators_json, {}) if metric else {}

    market_score = compute_market_sector_score(
        nifty_snapshot.get("daily_change_pct"),
        nifty_snapshot.get("monthly_change_pct"),
        sector_avg_news=sector_avg_news,
    )
    data_hash = _build_data_hash(news_impact, metric, market_score)

    latest_rec = (
        session.query(InvestmentRecommendation)
        .filter(InvestmentRecommendation.company_id == company.company_id)
        .order_by(InvestmentRecommendation.timestamp.desc())
        .first()
    )
    if latest_rec and latest_rec.data_hash == data_hash:
        return latest_rec

    result = evaluate_investment_score(
        company_name=company.company_name,
        nse_symbol=company.nse_symbol,
        news_impact=news_impact,
        technical_data=tech,
        fundamental_data=fund,
        market_score=market_score,
        use_llm_explanation=use_llm_explanation,
    )

    rec = InvestmentRecommendation(
        company_id=company.company_id,
        timestamp=utcnow(),
        recommendation=result["recommendation"],
        overall_score=result["overall_score"],
        news_score=result["news_score"],
        fundamental_score=result["fundamental_score"],
        technical_score=result["technical_score"],
        market_score=result["market_score"],
        confidence=result["confidence"],
        risk_override_applied=result["risk_override_applied"],
        override_reason=result["override_reason"],
        data_hash=data_hash,
        explanation=result["explanation"],
        positive_factors_json=_json_dumps(result["positive_factors"]),
        negative_factors_json=_json_dumps(result["negative_factors"]),
        risk_factors_json=_json_dumps(result["risk_factors"]),
        invalidation_conditions_json=_json_dumps(result["invalidation_conditions"]),
        source_urls_json=_json_dumps(result["source_urls"]),
    )
    session.add(rec)
    session.commit()
    return rec


def refresh_all_recommendations(
    session: Session,
    nifty_snapshot: Dict,
    use_llm_explanations: bool = False,
) -> Dict:
    """Compute sector-averaged news scores and refresh recommendations for all Nifty 50."""
    companies = session.query(Company).order_by(Company.nse_symbol).all()
    sector_scores: Dict[str, List[float]] = {}
    for c in companies:
        ni = get_company_news_impact(session, c.company_id)
        if ni["article_count"] > 0:
            sector_scores.setdefault(c.sector, []).append(ni["news_impact_score"])

    sector_avgs = {
        sec: (sum(vals) / len(vals)) for sec, vals in sector_scores.items() if vals
    }

    created_or_kept = 0
    for c in companies:
        generate_and_store_recommendation(
            session,
            c,
            nifty_snapshot=nifty_snapshot,
            sector_avg_news=sector_avgs.get(c.sector, 0.0),
            use_llm_explanation=use_llm_explanations,
        )
        created_or_kept += 1
    return {"processed": created_or_kept, "sectors_with_news": len(sector_avgs)}
