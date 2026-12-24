"""Phase 3 tests: Verified Articles KPI, corroboration, strict material overrides & horizon separation."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone

from intelligence.config import DEFAULT_RSS_SOURCES
from intelligence.database import NewsAnalysis, NewsArticle, get_session, init_db
from intelligence.sentiment_engine import compute_company_news_impact


def test_official_disclosure_sources_registered():
    tiers = {s.source_tier for s in DEFAULT_RSS_SOURCES}
    assert "official" in tiers
    assert "regulatory" in tiers


def test_verified_articles_kpi_excludes_unverified_and_duplicates(monkeypatch):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    url = f"sqlite:///{path}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.delenv("ENV", raising=False)
    try:
        init_db(url)
        s = get_session(url)
        try:
            a1 = NewsArticle(
                headline="Reliance Q4 profit rises 12%",
                source="Economic Times",
                source_tier="established",
                source_credibility=0.85,
                source_url="https://ex.com/a1",
                content_hash="h1",
                is_verified=True,
            )
            a2 = NewsArticle(
                headline="Unconfirmed rumour about Reliance",
                source="Economic Times",
                source_tier="unverified",
                source_credibility=0.25,
                source_url="https://ex.com/a2",
                content_hash="h2",
                is_verified=False,
            )
            s.add_all([a1, a2])
            s.flush()
            a3 = NewsArticle(
                headline="Reliance Q4 profit rises 12% copy",
                source="Mint",
                source_tier="established",
                source_credibility=0.86,
                source_url="https://ex.com/a3",
                content_hash="h3",
                duplicate_of_id=a1.article_id,
                is_verified=True,
            )
            s.add(a3)
            s.commit()
        finally:
            s.close()

        import app as flask_app

        res = flask_app.app.test_client().get("/api/intel/overview")
        assert res.status_code == 200
        d = res.get_json()
        assert d["article_count"] == 1
        assert d["total_canonical_articles"] == 2
        assert d["unverified_articles"] == 1
    finally:
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


def test_single_uncorroborated_established_article_does_not_trigger_override():
    now = datetime.now(timezone.utc)
    art = NewsArticle(
        headline="Single outlet reports possible penalty",
        source="Single Blog",
        source_tier="established",
        source_credibility=0.82,
        source_url="https://ex.com/single",
        published_at=now,
        content_hash="s1",
        is_verified=True,
    )
    analysis = NewsAnalysis(
        article=art,
        sentiment="Negative",
        sentiment_score=-0.70,
        event_category="Regulatory Penalty",
        impact_magnitude="High",
        expected_time_horizon="Short Term",
        financial_relevance=0.80,
        confidence=0.75,
    )
    res = compute_company_news_impact([analysis], now=now)
    assert res["material_negative_risk"] is False
    assert res["short_term_reaction_score"] is not None
    assert res["long_term_business_score"] is None


def test_regulatory_source_triggers_material_override():
    now = datetime.now(timezone.utc)
    art = NewsArticle(
        headline="SEBI imposes regulatory penalty order",
        source="SEBI Press Releases",
        source_tier="regulatory",
        source_credibility=0.98,
        source_url="https://sebi.gov.in/order-2",
        published_at=now,
        content_hash="reg1",
        is_verified=True,
    )
    analysis = NewsAnalysis(
        article=art,
        sentiment="Strongly Negative",
        sentiment_score=-0.90,
        event_category="Regulatory Penalty",
        impact_magnitude="Material",
        expected_time_horizon="Long Term",
        financial_relevance=0.95,
        confidence=0.90,
    )
    res = compute_company_news_impact([analysis], now=now)
    assert res["material_negative_risk"] is True
    assert res["news_impact_score"] <= -55.0
    assert res["long_term_business_score"] is not None
