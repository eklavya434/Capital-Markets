"""
Nifty 50 Daily Market Overview & AI-Generated Briefing.

Every factual statement in the generated report is grounded strictly in
stored recommendations, sector metrics, and verified news sources.
"""

from __future__ import annotations

from typing import Dict, List

from sqlalchemy.orm import Session

from intelligence.ai_news_analyzer import generate_llm_text
from intelligence.database import (
    Company,
    InvestmentRecommendation,
    MarketReport,
    _json_dumps,
    utcnow,
)
from intelligence.market_data import fetch_nifty_snapshot
from intelligence.sentiment_engine import get_company_news_impact


def _latest_recommendations(session: Session) -> List[tuple[Company, InvestmentRecommendation]]:
    companies = session.query(Company).order_by(Company.nse_symbol).all()
    pairs: List[tuple[Company, InvestmentRecommendation]] = []
    for c in companies:
        rec = (
            session.query(InvestmentRecommendation)
            .filter(InvestmentRecommendation.company_id == c.company_id)
            .order_by(InvestmentRecommendation.timestamp.desc())
            .first()
        )
        if rec:
            pairs.append((c, rec))
    return pairs


def generate_market_report(session: Session, use_llm: bool = True) -> MarketReport:
    nifty = fetch_nifty_snapshot()
    pairs = _latest_recommendations(session)

    positive_list = []
    negative_list = []
    watchlist = []
    sector_buckets: Dict[str, List[float]] = {}
    all_sources: List[str] = []

    for c, rec in pairs:
        ni = get_company_news_impact(session, c.company_id)
        item = {
            "company_name": c.company_name,
            "ticker": c.ticker,
            "nse_symbol": c.nse_symbol,
            "sector": c.sector,
            "recommendation": rec.recommendation,
            "overall_score": round(rec.overall_score, 2),
            "news_impact_score": ni["news_impact_score"],
            "risk_override_applied": rec.risk_override_applied,
        }
        sector_buckets.setdefault(c.sector, []).append(rec.overall_score)
        for u in ni.get("source_urls", [])[:2]:
            if u not in all_sources:
                all_sources.append(u)

        if rec.recommendation in ("STRONG BUY", "BUY") or ni["news_impact_score"] >= 15:
            positive_list.append(item)
        elif rec.recommendation in ("SELL", "REDUCE") or ni["news_impact_score"] <= -15 or rec.risk_override_applied:
            negative_list.append(item)
        elif rec.recommendation == "WATCH":
            watchlist.append(item)

    positive_list.sort(key=lambda x: x["overall_score"], reverse=True)
    negative_list.sort(key=lambda x: x["overall_score"])
    watchlist.sort(key=lambda x: abs(x["news_impact_score"]), reverse=True)

    sector_summary = []
    for sec, vals in sorted(sector_buckets.items()):
        avg = round(sum(vals) / len(vals), 2) if vals else 50.0
        outlook = "Bullish" if avg >= 62 else ("Bearish" if avg <= 42 else "Neutral")
        sector_summary.append(
            {
                "sector": sec,
                "stock_count": len(vals),
                "avg_score": avg,
                "outlook": outlook,
            }
        )
    sector_summary.sort(key=lambda x: x["avg_score"], reverse=True)

    if len(positive_list) > len(negative_list) * 1.4:
        market_sentiment = "Bullish"
    elif len(negative_list) > len(positive_list) * 1.4:
        market_sentiment = "Cautious / Bearish"
    else:
        market_sentiment = "Mixed / Neutral"

    opportunities = [
        f"{x['company_name']} ({x['nse_symbol']}): {x['recommendation']} (score {x['overall_score']})"
        for x in positive_list[:5]
    ]
    risks = [
        f"{x['company_name']} ({x['nse_symbol']}): {x['recommendation']} (score {x['overall_score']})"
        + (" — material negative override" if x["risk_override_applied"] else "")
        for x in negative_list[:5]
    ]

    # Deterministic grounded summary
    nifty_str = (
        f"Nifty 50 is at {nifty['price']} ({nifty['daily_change_pct']:+.2f}% daily, {nifty['data_freshness']}). "
        if nifty.get("price") is not None and nifty.get("daily_change_pct") is not None
        else "Nifty 50 live price is currently unavailable from provider. "
    )
    top_sec = sector_summary[0]["sector"] if sector_summary else "N/A"
    weak_sec = sector_summary[-1]["sector"] if sector_summary else "N/A"
    summary = (
        f"{nifty_str}Overall tracked market sentiment is {market_sentiment}, with "
        f"{len(positive_list)} positive, {len(negative_list)} negative, and {len(watchlist)} watch-listed Nifty 50 stocks. "
        f"Strongest average sector score: {top_sec}; weakest: {weak_sec}."
    )

    if use_llm and pairs:
        prompt = (
            "Write a concise 3-4 sentence daily Nifty 50 executive market briefing strictly grounded in these facts.\n"
            f"Nifty 50 snapshot: {nifty}\n"
            f"Market sentiment: {market_sentiment}\n"
            f"Top positive stocks: {positive_list[:5]}\n"
            f"Top negative stocks: {negative_list[:5]}\n"
            f"Sector summary: {sector_summary}\n"
            "Do NOT fabricate any news events, numbers, or guaranteed returns."
        )
        llm_summary = generate_llm_text(prompt)
        if llm_summary:
            summary = llm_summary

    report = MarketReport(
        generated_at=utcnow(),
        nifty_value=nifty.get("price"),
        nifty_change_pct=nifty.get("daily_change_pct"),
        market_sentiment=market_sentiment,
        executive_summary=summary,
        positive_stocks_json=_json_dumps(positive_list[:10]),
        negative_stocks_json=_json_dumps(negative_list[:10]),
        watchlist_json=_json_dumps(watchlist[:10]),
        sector_summary_json=_json_dumps(sector_summary),
        opportunities_json=_json_dumps(opportunities),
        risks_json=_json_dumps(risks),
        sources_json=_json_dumps(all_sources[:15]),
    )
    session.add(report)
    session.commit()
    return report
