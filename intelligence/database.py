"""
Database schema & session management using SQLAlchemy 2.x.

Uses SQLite locally (data/intelligence.db) by default and seamlessly
switches to PostgreSQL when DATABASE_URL is configured (e.g., on Vercel
with Neon or Supabase).

Historical investment recommendations are strictly append-only so users
can inspect how recommendations changed over time.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from intelligence.config import get_config, validate_production_database_url

Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _json_dumps(value: Any) -> str:
    return json.dumps(value if value is not None else [], ensure_ascii=False)


def _json_loads(raw: Optional[str], default: Any = None) -> Any:
    if not raw:
        return [] if default is None else default
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return [] if default is None else default


class Company(Base):
    __tablename__ = "companies"

    company_id = Column(Integer, primary_key=True, autoincrement=True)
    company_name = Column(String(160), nullable=False)
    ticker = Column(String(32), nullable=False, unique=True, index=True)  # e.g. RELIANCE.NS
    nse_symbol = Column(String(24), nullable=False, index=True)  # e.g. RELIANCE
    bse_ticker = Column(String(24), nullable=True)
    sector = Column(String(100), nullable=False, index=True)
    industry = Column(String(120), nullable=False)
    aliases_json = Column(Text, default="[]")

    analyses = relationship("NewsAnalysis", back_populates="company")
    metrics = relationship("StockMetric", back_populates="company")
    recommendations = relationship("InvestmentRecommendation", back_populates="company")

    def to_dict(self) -> dict:
        return {
            "company_id": self.company_id,
            "company_name": self.company_name,
            "ticker": self.ticker,
            "nse_symbol": self.nse_symbol,
            "bse_ticker": self.bse_ticker,
            "sector": self.sector,
            "industry": self.industry,
            "aliases": _json_loads(self.aliases_json, []),
        }


class NewsArticle(Base):
    __tablename__ = "news_articles"

    article_id = Column(Integer, primary_key=True, autoincrement=True)
    headline = Column(String(500), nullable=False)
    source = Column(String(160), nullable=False, index=True)
    source_tier = Column(String(32), nullable=False, default="established")
    source_credibility = Column(Float, nullable=False, default=0.8)
    source_url = Column(String(1000), nullable=False, unique=True)
    published_at = Column(DateTime(timezone=True), nullable=True, index=True)
    collected_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    excerpt = Column(Text, default="")
    content_hash = Column(String(64), nullable=False, index=True)
    duplicate_of_id = Column(Integer, ForeignKey("news_articles.article_id"), nullable=True)
    is_verified = Column(Boolean, nullable=False, default=True)

    analyses = relationship("NewsAnalysis", back_populates="article")

    def to_dict(self) -> dict:
        return {
            "article_id": self.article_id,
            "headline": self.headline,
            "source": self.source,
            "source_tier": self.source_tier,
            "source_credibility": self.source_credibility,
            "source_url": self.source_url,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "collected_at": self.collected_at.isoformat() if self.collected_at else None,
            "excerpt": self.excerpt,
            "content_hash": self.content_hash,
            "duplicate_of_id": self.duplicate_of_id,
            "is_verified": self.is_verified,
        }


class NewsAnalysis(Base):
    __tablename__ = "news_analysis"
    __table_args__ = (
        UniqueConstraint("article_id", "company_id", name="uq_article_company"),
    )

    analysis_id = Column(Integer, primary_key=True, autoincrement=True)
    article_id = Column(Integer, ForeignKey("news_articles.article_id"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("companies.company_id"), nullable=False, index=True)
    sentiment = Column(String(32), nullable=False, default="Neutral")
    sentiment_score = Column(Float, nullable=False, default=0.0)
    event_category = Column(String(100), nullable=False, default="General")
    impact_magnitude = Column(String(24), nullable=False, default="Low")  # Low, Medium, High, Material
    expected_time_horizon = Column(String(32), nullable=False, default="Short Term")
    financial_relevance = Column(Float, nullable=False, default=0.5)
    summary = Column(Text, default="")
    key_developments_json = Column(Text, default="[]")
    financial_implications_json = Column(Text, default="[]")
    risks_json = Column(Text, default="[]")
    confidence = Column(Float, nullable=False, default=0.5)
    llm_model = Column(String(80), nullable=True)
    analysis_status = Column(String(40), nullable=False, default="completed")  # completed, insufficient_info, fallback
    analyzed_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    article = relationship("NewsArticle", back_populates="analyses")
    company = relationship("Company", back_populates="analyses")

    def to_dict(self, include_article: bool = False, include_company: bool = False) -> dict:
        data = {
            "analysis_id": self.analysis_id,
            "article_id": self.article_id,
            "company_id": self.company_id,
            "sentiment": self.sentiment,
            "sentiment_score": round(self.sentiment_score, 4),
            "event_category": self.event_category,
            "impact_magnitude": self.impact_magnitude,
            "expected_time_horizon": self.expected_time_horizon,
            "financial_relevance": round(self.financial_relevance, 4),
            "summary": self.summary,
            "key_developments": _json_loads(self.key_developments_json, []),
            "financial_implications": _json_loads(self.financial_implications_json, []),
            "risks": _json_loads(self.risks_json, []),
            "confidence": round(self.confidence, 4),
            "llm_model": self.llm_model,
            "analysis_status": self.analysis_status,
            "analyzed_at": self.analyzed_at.isoformat() if self.analyzed_at else None,
        }
        if include_article and self.article is not None:
            data["headline"] = self.article.headline
            data["source"] = self.article.source
            data["source_tier"] = self.article.source_tier
            data["source_credibility"] = self.article.source_credibility
            data["source_url"] = self.article.source_url
            data["published_at"] = (
                self.article.published_at.isoformat() if self.article.published_at else None
            )
            data["duplicate_of_id"] = self.article.duplicate_of_id
            data["is_verified"] = self.article.is_verified
        if include_company and self.company is not None:
            data["company_name"] = self.company.company_name
            data["ticker"] = self.company.ticker
            data["nse_symbol"] = self.company.nse_symbol
            data["sector"] = self.company.sector
        return data


class StockMetric(Base):
    __tablename__ = "stock_metrics"

    metric_id = Column(Integer, primary_key=True, autoincrement=True)
    company_id = Column(Integer, ForeignKey("companies.company_id"), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    data_freshness = Column(String(32), nullable=False, default="end_of_day")
    price = Column(Float, nullable=True)
    prev_close = Column(Float, nullable=True)
    daily_change_pct = Column(Float, nullable=True)
    weekly_change_pct = Column(Float, nullable=True)
    monthly_change_pct = Column(Float, nullable=True)
    high_52w = Column(Float, nullable=True)
    low_52w = Column(Float, nullable=True)
    volume = Column(Float, nullable=True)
    technical_indicators_json = Column(Text, default="{}")
    fundamental_indicators_json = Column(Text, default="{}")

    company = relationship("Company", back_populates="metrics")

    def to_dict(self) -> dict:
        return {
            "metric_id": self.metric_id,
            "company_id": self.company_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "data_freshness": self.data_freshness,
            "price": self.price,
            "prev_close": self.prev_close,
            "daily_change_pct": self.daily_change_pct,
            "weekly_change_pct": self.weekly_change_pct,
            "monthly_change_pct": self.monthly_change_pct,
            "high_52w": self.high_52w,
            "low_52w": self.low_52w,
            "volume": self.volume,
            "technical_indicators": _json_loads(self.technical_indicators_json, {}),
            "fundamental_indicators": _json_loads(self.fundamental_indicators_json, {}),
        }


class InvestmentRecommendation(Base):
    """Append-only history of investment recommendations per company."""
    __tablename__ = "investment_recommendations"

    recommendation_id = Column(Integer, primary_key=True, autoincrement=True)
    company_id = Column(Integer, ForeignKey("companies.company_id"), nullable=False, index=True)
    timestamp = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    recommendation = Column(String(24), nullable=False, index=True)
    overall_score = Column(Float, nullable=False)
    news_score = Column(Float, nullable=False)
    fundamental_score = Column(Float, nullable=False)
    technical_score = Column(Float, nullable=False)
    market_score = Column(Float, nullable=False)
    confidence = Column(Float, nullable=False)
    risk_override_applied = Column(Boolean, nullable=False, default=False)
    override_reason = Column(String(300), nullable=True)
    data_hash = Column(String(64), nullable=True, index=True)
    explanation = Column(Text, default="")
    positive_factors_json = Column(Text, default="[]")
    negative_factors_json = Column(Text, default="[]")
    risk_factors_json = Column(Text, default="[]")
    invalidation_conditions_json = Column(Text, default="[]")
    source_urls_json = Column(Text, default="[]")

    company = relationship("Company", back_populates="recommendations")

    def to_dict(self, include_company: bool = False) -> dict:
        data = {
            "recommendation_id": self.recommendation_id,
            "company_id": self.company_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "recommendation": self.recommendation,
            "overall_score": round(self.overall_score, 2),
            "news_score": round(self.news_score, 2),
            "fundamental_score": round(self.fundamental_score, 2),
            "technical_score": round(self.technical_score, 2),
            "market_score": round(self.market_score, 2),
            "confidence": round(self.confidence, 3),
            "risk_override_applied": self.risk_override_applied,
            "override_reason": self.override_reason,
            "explanation": self.explanation,
            "positive_factors": _json_loads(self.positive_factors_json, []),
            "negative_factors": _json_loads(self.negative_factors_json, []),
            "risk_factors": _json_loads(self.risk_factors_json, []),
            "invalidation_conditions": _json_loads(self.invalidation_conditions_json, []),
            "source_urls": _json_loads(self.source_urls_json, []),
        }
        if include_company and self.company is not None:
            data["company_name"] = self.company.company_name
            data["ticker"] = self.company.ticker
            data["nse_symbol"] = self.company.nse_symbol
            data["sector"] = self.company.sector
        return data


class MarketReport(Base):
    __tablename__ = "market_reports"

    report_id = Column(Integer, primary_key=True, autoincrement=True)
    generated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    nifty_value = Column(Float, nullable=True)
    nifty_change_pct = Column(Float, nullable=True)
    market_sentiment = Column(String(40), nullable=False, default="Neutral")
    executive_summary = Column(Text, default="")
    positive_stocks_json = Column(Text, default="[]")
    negative_stocks_json = Column(Text, default="[]")
    watchlist_json = Column(Text, default="[]")
    sector_summary_json = Column(Text, default="[]")
    opportunities_json = Column(Text, default="[]")
    risks_json = Column(Text, default="[]")
    sources_json = Column(Text, default="[]")

    def to_dict(self) -> dict:
        return {
            "report_id": self.report_id,
            "generated_at": self.generated_at.isoformat() if self.generated_at else None,
            "nifty_value": self.nifty_value,
            "nifty_change_pct": self.nifty_change_pct,
            "market_sentiment": self.market_sentiment,
            "executive_summary": self.executive_summary,
            "positive_stocks": _json_loads(self.positive_stocks_json, []),
            "negative_stocks": _json_loads(self.negative_stocks_json, []),
            "watchlist": _json_loads(self.watchlist_json, []),
            "sector_summary": _json_loads(self.sector_summary_json, []),
            "opportunities": _json_loads(self.opportunities_json, []),
            "risks": _json_loads(self.risks_json, []),
            "sources": _json_loads(self.sources_json, []),
        }


class JobRunLog(Base):
    __tablename__ = "job_run_logs"

    run_id = Column(Integer, primary_key=True, autoincrement=True)
    job_name = Column(String(80), nullable=False, index=True)
    started_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(32), nullable=False, default="running")
    details_json = Column(Text, default="{}")


# Engine / Session singletons (keyed by database_url for clean test isolation)
_ENGINES: dict[str, Any] = {}
_SESSION_FACTORIES: dict[str, sessionmaker] = {}


def get_engine(database_url: Optional[str] = None):
    url = database_url if database_url is not None else get_config().database_url
    if database_url is None:
        validate_production_database_url(url)
    # Normalize postgres:// / postgresql:// to explicitly use psycopg2-binary (bundled in requirements.txt)
    if url.startswith("postgres://"):
        url = "postgresql+psycopg2://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    if url not in _ENGINES:
        if url.startswith("sqlite:///"):
            db_path = url.replace("sqlite:///", "", 1)
            if db_path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        pool_kwargs = {} if url.startswith("sqlite") else {"pool_pre_ping": True}
        _ENGINES[url] = create_engine(url, connect_args=connect_args, future=True, **pool_kwargs)
    return _ENGINES[url]


def check_database_health(database_url: Optional[str] = None) -> dict:
    """Execute a lightweight SELECT 1 health check and report latency & dialect."""
    started = time.perf_counter()
    try:
        engine = get_engine(database_url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        dialect = engine.dialect.name
        return {
            "ok": True,
            "dialect": dialect,
            "persistent": dialect != "sqlite",
            "latency_ms": latency_ms,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "ok": False,
            "dialect": None,
            "persistent": False,
            "latency_ms": latency_ms,
            "error": str(exc),
        }


def recover_stale_jobs(session, max_age_minutes: Optional[int] = None) -> int:
    """Mark stuck 'running' JobRunLog rows older than max_age_minutes as 'timed_out'."""
    age_min = max_age_minutes if max_age_minutes is not None else get_config().job_stale_minutes
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=age_min)
    running = session.query(JobRunLog).filter(JobRunLog.status == "running").all()
    recovered = 0
    for job in running:
        started = job.started_at
        if started is None:
            continue
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if started < cutoff:
            job.status = "timed_out"
            job.finished_at = utcnow()
            details = _json_loads(job.details_json, {})
            details["recovery_note"] = f"Marked timed_out after exceeding {age_min}m running limit."
            job.details_json = _json_dumps(details)
            recovered += 1
    if recovered:
        session.commit()
    return recovered


def get_session(database_url: Optional[str] = None):
    url = database_url or get_config().database_url
    if url not in _SESSION_FACTORIES:
        engine = get_engine(url)
        _SESSION_FACTORIES[url] = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return _SESSION_FACTORIES[url]()


def init_db(database_url: Optional[str] = None) -> None:
    """Create tables if needed and seed the master Nifty 50 company registry."""
    engine = get_engine(database_url)
    Base.metadata.create_all(engine)

    from intelligence.company_mapper import NIFTY_50_COMPANIES

    session = get_session(database_url)
    try:
        existing = {c.ticker for c in session.query(Company.ticker).all()}
        added = 0
        for entry in NIFTY_50_COMPANIES:
            if entry["ticker"] not in existing:
                session.add(
                    Company(
                        company_name=entry["company_name"],
                        ticker=entry["ticker"],
                        nse_symbol=entry["nse_symbol"],
                        bse_ticker=entry.get("bse_ticker"),
                        sector=entry["sector"],
                        industry=entry["industry"],
                        aliases_json=_json_dumps(entry.get("aliases", [])),
                    )
                )
                added += 1
        if added:
            session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
