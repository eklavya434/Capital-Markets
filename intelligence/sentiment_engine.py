"""
Stock-Level News Impact & Weighted Sentiment Engine.

Calculates a normalized News Impact Score in [-100, +100] per Nifty 50 company
using configurable weights:
- Sentiment: 30%
- Event importance: 25%
- Source credibility: 15%
- News freshness (exponential time decay): 15%
- Financial relevance: 15%

Design safeguards:
- Syndicated duplicate articles (duplicate_of_id IS NOT NULL) are excluded.
- Unverified reports/rumours do NOT independently trigger material overrides.
- A high-confidence material event applies an event-level override so it cannot
  be diluted by multiple minor routine articles.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from intelligence.config import (
    MATERIAL_NEGATIVE_EVENTS,
    MATERIAL_POSITIVE_EVENTS,
    NewsWeightConfig,
    get_config,
)
from intelligence.database import NewsAnalysis, NewsArticle

IMPACT_MAP = {
    "Low": 0.25,
    "Medium": 0.55,
    "High": 0.82,
    "Material": 1.00,
}


def compute_freshness_score(
    published_at: Optional[datetime],
    now: Optional[datetime] = None,
    half_life_days: float = 7.0,
) -> float:
    """Exponential time decay score in (0, 1]."""
    ref = now or datetime.now(timezone.utc)
    if published_at is None:
        return 0.40
    pub = published_at if published_at.tzinfo else published_at.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (ref - pub).total_seconds() / 86400.0)
    if half_life_days <= 0:
        return 1.0
    return round(math.exp(-math.log(2) * (age_days / half_life_days)), 4)


def _outlook_label(score_100: float) -> str:
    if score_100 >= 40:
        return "Strongly Positive"
    if score_100 >= 12:
        return "Positive"
    if score_100 <= -40:
        return "Strongly Negative"
    if score_100 <= -12:
        return "Negative"
    return "Neutral"


def compute_company_news_impact(
    analyses: List[NewsAnalysis],
    weight_cfg: Optional[NewsWeightConfig] = None,
    now: Optional[datetime] = None,
) -> Dict:
    """
    Deterministic weighted news impact calculator for a list of NewsAnalysis
    rows joined with their NewsArticle.
    """
    cfg = weight_cfg or get_config().news_weights
    w = cfg.normalized()
    ref_time = now or datetime.now(timezone.utc)

    # Filter out syndicated duplicates
    canonical = [a for a in analyses if a.article is not None and a.article.duplicate_of_id is None]
    if not canonical:
        return {
            "news_impact_score": 0.0,
            "sentiment_label": "Neutral",
            "article_count": 0,
            "positive_count": 0,
            "negative_count": 0,
            "neutral_count": 0,
            "avg_freshness": 0.0,
            "avg_credibility": 0.0,
            "material_override": None,
            "material_negative_risk": False,
            "material_negative_reason": None,
            "short_term_outlook": "Neutral",
            "medium_term_outlook": "Neutral",
            "long_term_outlook": "Neutral",
            "top_developments": [],
            "source_urls": [],
        }

    positive_count = 0
    negative_count = 0
    neutral_count = 0
    total_weight = 0.0
    weighted_sum = 0.0
    freshness_vals: List[float] = []
    credibility_vals: List[float] = []

    horizon_buckets: Dict[str, List[float]] = {
        "Short Term": [],
        "Medium Term": [],
        "Long Term": [],
    }

    material_neg_hit: Optional[str] = None
    material_pos_hit: Optional[str] = None
    distinct_publishers = {
        (a.article.source or "").strip().lower()
        for a in canonical
        if a.article is not None and a.article.is_verified
    }
    corroborated_sources = len(distinct_publishers)

    ranked_items = []
    for a in canonical:
        art: NewsArticle = a.article
        sent_score = max(-1.0, min(1.0, float(a.sentiment_score or 0.0)))
        if a.sentiment in ("Strongly Positive", "Positive") or sent_score >= 0.15:
            positive_count += 1
        elif a.sentiment in ("Strongly Negative", "Negative") or sent_score <= -0.15:
            negative_count += 1
        else:
            neutral_count += 1

        importance = IMPACT_MAP.get(a.impact_magnitude, 0.35)
        credibility = max(0.1, min(1.0, float(art.source_credibility or 0.5)))
        freshness = compute_freshness_score(art.published_at, now=ref_time, half_life_days=cfg.decay_half_life_days)
        relevance = max(0.1, min(1.0, float(a.financial_relevance or 0.5)))

        freshness_vals.append(freshness)
        credibility_vals.append(credibility)

        # Unverified articles are heavily down-weighted and cannot trigger overrides
        unverified_dampener = 0.25 if not art.is_verified else 1.0

        # Quality/weight factor determines how strongly this article pulls the score
        quality_weight = (
            w["event_importance"] * importance
            + w["source_credibility"] * credibility
            + w["news_freshness"] * freshness
            + w["financial_relevance"] * relevance
        ) * unverified_dampener

        # Sentiment magnitude scaled by the article's weighted component
        article_signal = (
            sent_score
            * (
                w["sentiment"]
                + w["event_importance"] * importance
                + w["source_credibility"] * credibility
                + w["news_freshness"] * freshness
                + w["financial_relevance"] * relevance
            )
            * 100.0
        )

        weighted_sum += article_signal * max(0.05, quality_weight)
        total_weight += max(0.05, quality_weight)

        horizon = a.expected_time_horizon if a.expected_time_horizon in horizon_buckets else "Short Term"
        horizon_buckets[horizon].append(sent_score * 100.0)

        # Stricter material-event override: requires verified high-credibility source,
        # strong confidence (>= 0.70), recent freshness (>= 0.40), AND either official/regulatory
        # provenance OR multi-publisher corroboration.
        cat_lower = (a.event_category or "").strip().lower()
        is_authoritative = art.source_tier in ("official", "regulatory")
        is_corroborated = is_authoritative or corroborated_sources >= 2
        is_verified_high = (
            art.is_verified
            and credibility >= 0.80
            and float(a.confidence or 0.0) >= 0.70
            and is_corroborated
        )
        if is_verified_high and a.impact_magnitude in ("Material", "High") and freshness >= 0.40:
            if sent_score <= -0.60 or cat_lower in MATERIAL_NEGATIVE_EVENTS:
                if sent_score < 0 and (material_neg_hit is None):
                    material_neg_hit = f"{a.event_category}: {art.headline[:120]}"
            elif sent_score >= 0.65 and cat_lower in MATERIAL_POSITIVE_EVENTS:
                if material_pos_hit is None:
                    material_pos_hit = f"{a.event_category}: {art.headline[:120]}"

        ranked_items.append((abs(article_signal) * quality_weight, a, art))

    base_score = weighted_sum / total_weight if total_weight > 0 else 0.0
    base_score = max(-100.0, min(100.0, round(base_score, 2)))

    # Material event override prevents dilution by minor routine news
    override_note: Optional[str] = None
    if material_neg_hit:
        base_score = min(base_score, -55.0)
        override_note = f"Material negative event override: {material_neg_hit}"
    elif material_pos_hit:
        base_score = max(base_score, 45.0)
        override_note = f"Material positive event override: {material_pos_hit}"

    ranked_items.sort(key=lambda x: x[0], reverse=True)
    top_devs = [
        {
            "headline": art.headline,
            "source": art.source,
            "sentiment": a.sentiment,
            "impact_magnitude": a.impact_magnitude,
            "event_category": a.event_category,
            "summary": a.summary,
            "source_url": art.source_url,
            "published_at": art.published_at.isoformat() if art.published_at else None,
            "is_verified": art.is_verified,
        }
        for _, a, art in ranked_items[:5]
    ]
    source_urls = list(dict.fromkeys(art.source_url for _, _, art in ranked_items[:8] if art.source_url))

    def _bucket_outlook(key: str) -> str:
        vals = horizon_buckets.get(key, [])
        if not vals:
            return "Neutral"
        return _outlook_label(sum(vals) / len(vals))

    def _bucket_score(key: str) -> Optional[float]:
        vals = horizon_buckets.get(key, [])
        if not vals:
            return None
        return round(sum(vals) / len(vals), 2)

    return {
        "news_impact_score": round(base_score, 2),
        "sentiment_label": _outlook_label(base_score),
        "article_count": len(canonical),
        "corroborated_sources": corroborated_sources,
        "positive_count": positive_count,
        "negative_count": negative_count,
        "neutral_count": neutral_count,
        "avg_freshness": round(sum(freshness_vals) / len(freshness_vals), 3),
        "avg_credibility": round(sum(credibility_vals) / len(credibility_vals), 3),
        "material_override": override_note,
        "material_negative_risk": material_neg_hit is not None,
        "material_negative_reason": material_neg_hit,
        "short_term_reaction_score": _bucket_score("Short Term"),
        "long_term_business_score": _bucket_score("Long Term"),
        "short_term_outlook": _bucket_outlook("Short Term"),
        "medium_term_outlook": _bucket_outlook("Medium Term"),
        "long_term_outlook": _bucket_outlook("Long Term"),
        "top_developments": top_devs,
        "source_urls": source_urls,
    }


def get_company_news_impact(
    session: Session,
    company_id: int,
    lookback_days: Optional[int] = None,
) -> Dict:
    cfg = get_config().news_weights
    days = lookback_days if lookback_days is not None else cfg.lookback_days
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    rows = (
        session.query(NewsAnalysis)
        .join(NewsArticle, NewsAnalysis.article_id == NewsArticle.article_id)
        .filter(
            NewsAnalysis.company_id == company_id,
            NewsArticle.duplicate_of_id.is_(None),
            NewsArticle.collected_at >= cutoff,
        )
        .order_by(NewsArticle.published_at.desc())
        .all()
    )
    return compute_company_news_impact(rows, weight_cfg=cfg)
