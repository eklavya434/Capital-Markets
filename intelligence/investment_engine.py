"""
Explainable Investment Decision-Support Engine (v3.0) for Nifty 50 stocks.

Core guarantees:
- Deterministic Python scoring across configurable pillars:
    News (30%), Fundamentals (30%), Technicals (20%), Market/Sector (20%).
- Explicit INSUFFICIENT_DATA state: missing evidence is NOT silently treated
  as neutral 50.0.
- Full input hashing (model_version, weights, news, fundamentals, technicals,
  market score, price, override) for append-only recommendation auditing.
- Independent risk constraint flags decoupled from the weighted score.
- The LLM is strictly read-only for natural-language explanations and can
  NEVER modify the deterministic recommendation or overall score.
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

MODEL_VERSION = "v3.0"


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


def compute_market_sector_score(
    nifty_daily_pct: Optional[float],
    nifty_monthly_pct: Optional[float],
    sector_avg_news: float = 0.0,
) -> float:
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

    has_news = int(news_impact.get("article_count", 0)) > 0
    raw_fund_score = fundamental_data.get("fundamental_score")
    has_fund = raw_fund_score is not None and float(fundamental_data.get("data_coverage_pct", 0.0)) > 0
    has_tech = technical_data.get("sma_20") is not None or technical_data.get("rsi_14") is not None

    news_raw = float(news_impact.get("news_impact_score", 0.0))  # -100..+100
    news_score = round(max(0.0, min(100.0, (news_raw + 100.0) / 2.0)), 2) if has_news else None
    fundamental_score = round(max(0.0, min(100.0, float(raw_fund_score))), 2) if has_fund else None
    technical_score = round(max(0.0, min(100.0, float(technical_data.get("technical_score", 50.0)))), 2) if has_tech else None
    mkt_score = round(max(0.0, min(100.0, float(market_score))), 2)

    # Independent risk constraints (evaluated separately from weighted score)
    risk_constraints: Dict[str, bool] = {
        "governance_override": bool(news_impact.get("material_negative_risk")),
        "overbought_risk": bool(technical_data.get("rsi_14") is not None and technical_data["rsi_14"] > 75),
        "debt_risk": bool(
            fundamental_data.get("debt_to_equity") is not None
            and (
                (fundamental_data["debt_to_equity"] / 100.0 if fundamental_data["debt_to_equity"] > 10 else fundamental_data["debt_to_equity"]) > 2.0
            )
            and fundamental_data.get("sector_profile") != "Banking & Financial Services"
        ),
        "low_data_coverage": float(fundamental_data.get("data_coverage_pct", 0.0)) < 35.0,
    }

    # Explicit INSUFFICIENT_DATA state when we lack core factual evidence
    if not has_news and not has_fund and not has_tech and not risk_constraints["governance_override"]:
        return {
            "model_version": MODEL_VERSION,
            "recommendation": "INSUFFICIENT_DATA",
            "overall_score": 0.0,
            "news_score": 0.0,
            "fundamental_score": 0.0,
            "technical_score": 0.0,
            "market_score": mkt_score,
            "confidence": 0.0,
            "risk_override_applied": False,
            "override_reason": None,
            "risk_constraints": risk_constraints,
            "explanation": (
                f"{company_name} ({nse_symbol}) is marked INSUFFICIENT_DATA because verified news, "
                "fundamental ratios, and price-based technical indicators are all unavailable."
            ),
            "positive_factors": [],
            "negative_factors": [],
            "risk_factors": ["Insufficient verified data to issue an investment classification."],
            "invalidation_conditions": ["Re-evaluate once market data and verified news are ingested."],
            "source_urls": [],
        }

    # Weighted sum strictly over AVAILABLE pillars (never impute fake 50.0!)
    weighted_total = 0.0
    active_weight = 0.0
    if news_score is not None:
        weighted_total += w["news"] * news_score
        active_weight += w["news"]
    if fundamental_score is not None:
        weighted_total += w["fundamental"] * fundamental_score
        active_weight += w["fundamental"]
    if technical_score is not None:
        weighted_total += w["technical"] * technical_score
        active_weight += w["technical"]
    weighted_total += w["market_sector"] * mkt_score
    active_weight += w["market_sector"]

    overall_score = round(weighted_total / active_weight, 2) if active_weight > 0 else 0.0

    rec = _classify_score(overall_score, cfg)
    override_applied = False
    override_reason: Optional[str] = None

    # Risk override: credible material negative event forces defensive classification
    if risk_constraints["governance_override"]:
        override_applied = True
        override_reason = news_impact.get("material_negative_reason") or "Credible material negative event detected"
        if rec in ("STRONG BUY", "BUY", "HOLD", "WATCH"):
            rec = "REDUCE" if overall_score >= 45.0 else "SELL"
        overall_score = min(overall_score, 39.0)

    # Guardrail: never issue STRONG BUY without reasonable fundamental coverage
    fund_coverage = float(fundamental_data.get("data_coverage_pct", 0.0))
    if rec == "STRONG BUY" and (not has_fund or fund_coverage < 35.0 or (fundamental_score or 0.0) < 58.0):
        rec = "BUY"
    if rec == "BUY" and (not has_news and not has_fund):
        rec = "WATCH"
    if rec == "BUY" and risk_constraints["debt_risk"]:
        rec = "WATCH"

    # Confidence reflects data availability across news, fundamentals, and technicals
    news_conf = (min(1.0, news_impact.get("article_count", 0) / 5.0) * float(news_impact.get("avg_credibility", 0.5) or 0.5)) if has_news else 0.0
    fund_conf = (fund_coverage / 100.0) if has_fund else 0.0
    tech_conf = 1.0 if technical_data.get("sma_50") is not None else (0.5 if has_tech else 0.0)
    confidence = round(max(0.10, min(0.95, 0.35 * news_conf + 0.40 * fund_conf + 0.25 * tech_conf)), 3)

    positive_factors: List[str] = []
    negative_factors: List[str] = []
    risk_factors: List[str] = []

    if has_news and news_raw >= 12:
        positive_factors.append(f"Positive verified news sentiment (impact score: +{news_raw})")
    elif has_news and news_raw <= -12:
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
    if risk_constraints["debt_risk"]:
        risk_factors.append("Elevated leverage constraint triggered (D/E > 2.0x outside financials).")
    if risk_constraints["low_data_coverage"]:
        risk_factors.append(f"Limited fundamental data coverage ({fund_coverage}% of sector profile scored).")
    if not has_news:
        risk_factors.append("No recent verified news articles in lookback window.")
    if risk_constraints["overbought_risk"]:
        risk_factors.append(f"Short-term overbought risk (RSI-14 at {technical_data['rsi_14']}).")
    if not risk_factors:
        risk_factors.append("Standard equity market volatility and sector/macro sensitivity apply.")

    invalidation_conditions = [
        "Sharp earnings miss, margin contraction, or adverse management commentary in upcoming results.",
        "Credible regulatory penalty, litigation, or corporate governance disclosure.",
        "Decisive breakdown below 200-DMA or deteriorating Nifty 50 macro regime.",
    ]

    explanation = (
        f"[{MODEL_VERSION}] {company_name} ({nse_symbol}) is classified as {rec} with an overall score of "
        f"{overall_score}/100 (News: {news_score if news_score is not None else 'N/A'}, "
        f"Fundamentals: {fundamental_score if fundamental_score is not None else 'N/A'}, "
        f"Technicals: {technical_score if technical_score is not None else 'N/A'}, "
        f"Market/Sector: {mkt_score}; confidence: {round(confidence * 100)}%)."
    )
    if override_applied and override_reason:
        explanation += f" Risk override triggered due to: {override_reason}."

    # LLM is strictly read-only for explanation text; NEVER modifies rec/score
    if use_llm_explanation:
        prompt = (
            f"Write a concise 2-3 sentence investment research rationale strictly using ONLY these verified metrics.\n"
            f"Company: {company_name} ({nse_symbol})\n"
            f"Locked Classification (DO NOT suggest changing): {rec} | Overall Score: {overall_score}/100 | Confidence: {round(confidence * 100)}%\n"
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
        "model_version": MODEL_VERSION,
        "recommendation": rec,
        "overall_score": overall_score,
        "news_score": news_score if news_score is not None else 0.0,
        "fundamental_score": fundamental_score if fundamental_score is not None else 0.0,
        "technical_score": technical_score if technical_score is not None else 0.0,
        "market_score": mkt_score,
        "confidence": confidence,
        "risk_override_applied": override_applied,
        "override_reason": override_reason,
        "risk_constraints": risk_constraints,
        "explanation": explanation,
        "positive_factors": positive_factors,
        "negative_factors": negative_factors,
        "risk_factors": risk_factors,
        "invalidation_conditions": invalidation_conditions,
        "source_urls": news_impact.get("source_urls", []),
    }


def _build_data_hash(
    news_impact: Dict,
    metric: Optional[StockMetric],
    tech: Dict,
    fund: Dict,
    market_score: float,
    weight_cfg: Optional[InvestmentWeightConfig] = None,
) -> str:
    cfg = weight_cfg or get_config().investment_weights
    payload = {
        "model_version": MODEL_VERSION,
        "weights": cfg.normalized(),
        "news_score": news_impact.get("news_impact_score"),
        "article_count": news_impact.get("article_count"),
        "corroborated_sources": news_impact.get("corroborated_sources"),
        "override": news_impact.get("material_negative_reason"),
        "price": metric.price if metric else None,
        "fundamental_score": fund.get("fundamental_score"),
        "fundamental_coverage": fund.get("data_coverage_pct"),
        "technical_score": tech.get("technical_score"),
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
    ONLY when underlying data, weights, or model_version have changed.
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
    data_hash = _build_data_hash(news_impact, metric, tech, fund, market_score)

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
    return {"processed": created_or_kept, "sectors_with_news": len(sector_avgs), "model_version": MODEL_VERSION}
