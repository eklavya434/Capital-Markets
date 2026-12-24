"""
Configuration for the AI-Powered Nifty 50 News Intelligence &
Investment Decision-Support Engine.

All weights, thresholds, and schedules are configurable via code or
environment variables so they can be documented, tuned, and tested
rather than treated as fixed constants.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List

# Automatically load .env when present (uses python-dotenv if available, stdlib fallback otherwise)
_ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
try:
    from dotenv import load_dotenv
    load_dotenv(_ENV_PATH)
except ImportError:
    if os.path.exists(_ENV_PATH):
        with open(_ENV_PATH, "r", encoding="utf-8") as _ef:
            for _line in _ef:
                _line = _line.strip()
                if not _line or _line.startswith("#") or "=" not in _line:
                    continue
                _k, _v = _line.split("=", 1)
                _k = _k.strip()
                _v = _v.strip().strip('"').strip("'")
                if _k and _k not in os.environ:
                    os.environ[_k] = _v


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_IS_SERVERLESS = bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
DEFAULT_SQLITE_PATH = os.path.join(BASE_DIR, "data", "intelligence.db")


def is_production() -> bool:
    """Return True when running in a production deployment environment."""
    return (
        os.getenv("ENV", "").lower() == "production"
        or os.getenv("FLASK_ENV", "").lower() == "production"
        or os.getenv("VERCEL_ENV", "").lower() == "production"
    )


def validate_production_database_url(database_url: str) -> None:
    """
    Fail loudly in production if DATABASE_URL is missing or uses ephemeral SQLite.
    Allows local SQLite for development and automated tests.
    """
    if not is_production():
        return
    url = (database_url or "").strip()
    if not url:
        raise RuntimeError(
            "Production startup rejected: DATABASE_URL is required (persistent PostgreSQL)."
        )
    if url.startswith("sqlite"):
        raise RuntimeError(
            "Production startup rejected: SQLite is not permitted in production. "
            "Configure a persistent PostgreSQL DATABASE_URL."
        )

# Disclaimer required across all intelligence views and API payloads
RESEARCH_DISCLAIMER = (
    "AI-generated investment research for informational and educational purposes. "
    "This is not personalised investment advice. Investment decisions involve market risk."
)


@dataclass(frozen=True)
class NewsWeightConfig:
    """Configurable weights for Stock-Level News Impact Score (-100 to +100)."""
    sentiment: float = _env_float("NEWS_WEIGHT_SENTIMENT", 0.30)
    event_importance: float = _env_float("NEWS_WEIGHT_IMPORTANCE", 0.25)
    source_credibility: float = _env_float("NEWS_WEIGHT_CREDIBILITY", 0.15)
    news_freshness: float = _env_float("NEWS_WEIGHT_FRESHNESS", 0.15)
    financial_relevance: float = _env_float("NEWS_WEIGHT_RELEVANCE", 0.15)
    decay_half_life_days: float = _env_float("NEWS_DECAY_HALF_LIFE_DAYS", 7.0)
    lookback_days: int = _env_int("NEWS_LOOKBACK_DAYS", 30)

    def normalized(self) -> Dict[str, float]:
        total = (
            self.sentiment
            + self.event_importance
            + self.source_credibility
            + self.news_freshness
            + self.financial_relevance
        )
        if total <= 0:
            return {
                "sentiment": 0.30,
                "event_importance": 0.25,
                "source_credibility": 0.15,
                "news_freshness": 0.15,
                "financial_relevance": 0.15,
            }
        return {
            "sentiment": self.sentiment / total,
            "event_importance": self.event_importance / total,
            "source_credibility": self.source_credibility / total,
            "news_freshness": self.news_freshness / total,
            "financial_relevance": self.financial_relevance / total,
        }


@dataclass(frozen=True)
class InvestmentWeightConfig:
    """Configurable weights for the explainable Investment Decision Engine."""
    news: float = _env_float("INV_WEIGHT_NEWS", 0.30)
    fundamental: float = _env_float("INV_WEIGHT_FUNDAMENTAL", 0.30)
    technical: float = _env_float("INV_WEIGHT_TECHNICAL", 0.20)
    market_sector: float = _env_float("INV_WEIGHT_MARKET", 0.20)

    # Recommendation score thresholds on a 0..100 scale
    strong_buy_min: float = _env_float("THRESHOLD_STRONG_BUY", 78.0)
    buy_min: float = _env_float("THRESHOLD_BUY", 64.0)
    hold_min: float = _env_float("THRESHOLD_HOLD", 48.0)
    watch_min: float = _env_float("THRESHOLD_WATCH", 38.0)
    reduce_min: float = _env_float("THRESHOLD_REDUCE", 26.0)

    def normalized(self) -> Dict[str, float]:
        total = self.news + self.fundamental + self.technical + self.market_sector
        if total <= 0:
            return {
                "news": 0.30,
                "fundamental": 0.30,
                "technical": 0.20,
                "market_sector": 0.20,
            }
        return {
            "news": self.news / total,
            "fundamental": self.fundamental / total,
            "technical": self.technical / total,
            "market_sector": self.market_sector / total,
        }


@dataclass(frozen=True)
class RSSSource:
    name: str
    url: str
    source_tier: str  # official, regulatory, established, analyst, unverified
    credibility_score: float  # 0.0 to 1.0


# Public RSS feeds prioritizing reliable Indian & global financial news sources.
# Paywalled sites requiring subscriptions are intentionally not scraped.
DEFAULT_RSS_SOURCES: List[RSSSource] = [
    RSSSource(
        name="Economic Times Markets",
        url="https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
        source_tier="established",
        credibility_score=0.85,
    ),
    RSSSource(
        name="Economic Times Stocks",
        url="https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
        source_tier="established",
        credibility_score=0.85,
    ),
    RSSSource(
        name="Moneycontrol Markets",
        url="https://www.moneycontrol.com/rss/marketreports.xml",
        source_tier="established",
        credibility_score=0.82,
    ),
    RSSSource(
        name="Moneycontrol Business",
        url="https://www.moneycontrol.com/rss/business.xml",
        source_tier="established",
        credibility_score=0.82,
    ),
    RSSSource(
        name="Business Standard Markets",
        url="https://www.business-standard.com/rss/markets-106.rss",
        source_tier="established",
        credibility_score=0.88,
    ),
    RSSSource(
        name="Mint Markets",
        url="https://www.livemint.com/rss/markets",
        source_tier="established",
        credibility_score=0.86,
    ),
    RSSSource(
        name="Mint Companies",
        url="https://www.livemint.com/rss/companies",
        source_tier="established",
        credibility_score=0.86,
    ),
    RSSSource(
        name="CNBC TV18 Market",
        url="https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml",
        source_tier="established",
        credibility_score=0.82,
    ),
    RSSSource(
        name="Financial Express Market",
        url="https://www.financialexpress.com/market/feed/",
        source_tier="established",
        credibility_score=0.80,
    ),
    RSSSource(
        name="BusinessLine Markets",
        url="https://www.thehindubusinessline.com/markets/feeder/default.rss",
        source_tier="established",
        credibility_score=0.85,
    ),
    RSSSource(
        name="RBI Press Releases",
        url="https://www.rbi.org.in/pressreleases_rss.xml",
        source_tier="regulatory",
        credibility_score=0.98,
    ),
    RSSSource(
        name="SEBI Press Releases",
        url="https://www.sebi.gov.in/sebirss.xml",
        source_tier="regulatory",
        credibility_score=0.98,
    ),
    RSSSource(
        name="NSE Corporate Announcements",
        url="https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
        source_tier="official",
        credibility_score=1.00,
    ),
    RSSSource(
        name="BSE Corporate Filings",
        url="https://www.bseindia.com/data/xml/notices.xml",
        source_tier="official",
        credibility_score=1.00,
    ),
]

SOURCE_TIER_SCORES: Dict[str, float] = {
    "official": 1.00,
    "regulatory": 0.98,
    "established": 0.84,
    "analyst": 0.65,
    "unverified": 0.25,
}

# Material event categories that can trigger override or high impact handling
MATERIAL_NEGATIVE_EVENTS = {
    "fraud",
    "fraud allegation",
    "regulatory penalty",
    "regulatory restriction",
    "governance issue",
    "debt default",
    "insolvency",
    "severe financial distress",
    "accounting irregularity",
    "sebi action",
    "ban",
    "license cancellation",
}

MATERIAL_POSITIVE_EVENTS = {
    "major contract win",
    "earnings beat",
    "debt reduction",
    "acquisition",
    "merger",
    "business expansion",
    "dividend hike",
    "buyback",
    "regulatory approval",
}


@dataclass
class IntelConfig:
    database_url: str = field(
        default_factory=lambda: os.getenv(
            "DATABASE_URL", f"sqlite:///{DEFAULT_SQLITE_PATH}"
        )
    )
    llm_provider: str = field(
        default_factory=lambda: os.getenv("LLM_PROVIDER", "gemini").lower()
    )
    gemini_api_key: str = field(
        default_factory=lambda: os.getenv("GEMINI_API_KEY", "")
    )
    gemini_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    )
    openai_api_key: str = field(
        default_factory=lambda: os.getenv("OPENAI_API_KEY", "")
    )
    openai_model: str = field(
        default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    )
    news_refresh_minutes: int = field(
        default_factory=lambda: _env_int("NEWS_REFRESH_MINUTES", 45)
    )
    cron_secret: str = field(
        default_factory=lambda: os.getenv("INTEL_CRON_SECRET", "").strip()
    )
    job_stale_minutes: int = field(
        default_factory=lambda: _env_int("JOB_STALE_MINUTES", 30)
    )
    market_cache_minutes: int = field(
        default_factory=lambda: _env_int("MARKET_CACHE_MINUTES", 15)
    )
    request_timeout_seconds: int = field(
        default_factory=lambda: _env_int("REQUEST_TIMEOUT_SECONDS", 12)
    )
    max_articles_per_source: int = field(
        default_factory=lambda: _env_int("MAX_ARTICLES_PER_SOURCE", 25)
    )
    dedup_similarity_threshold: float = field(
        default_factory=lambda: _env_float("DEDUP_SIMILARITY_THRESHOLD", 0.78)
    )
    user_agent: str = field(
        default_factory=lambda: os.getenv(
            "NEWS_USER_AGENT",
            "CapitalMarketsIntelBot/1.0 (+research-aggregator; educational)",
        )
    )
    news_weights: NewsWeightConfig = field(default_factory=NewsWeightConfig)
    investment_weights: InvestmentWeightConfig = field(
        default_factory=InvestmentWeightConfig
    )


def get_config() -> IntelConfig:
    """Return a fresh config reflecting current environment variables."""
    return IntelConfig()


# Indian equity market holidays (NSE) - extensible via env/config.
# Dates stored as YYYY-MM-DD strings.
NSE_HOLIDAYS_2026 = {
    "2026-01-26",
    "2026-03-03",
    "2026-03-26",
    "2026-03-31",
    "2026-04-03",
    "2026-04-14",
    "2026-05-01",
    "2026-05-27",
    "2026-06-26",
    "2026-09-14",
    "2026-10-02",
    "2026-10-20",
    "2026-11-08",
    "2026-11-10",
    "2026-11-24",
    "2026-12-25",
}
