"""
News cleaning, normalization, credibility classification, and deduplication.

Prevents syndicated copies of the same story from being counted as independent
positive or negative developments by combining:
1. Canonical URL check
2. SHA-256 content hash of normalized headline
3. Token/sequence similarity matching against recent stored articles
"""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from intelligence.company_mapper import identify_companies
from intelligence.config import SOURCE_TIER_SCORES, get_config
from intelligence.database import Company, NewsArticle, utcnow

_UNVERIFIED_MARKERS = re.compile(
    r"\b(rumour|rumor|unconfirmed|buzz|market chatter|sources say|speculation|hearsay|unverified)\b",
    re.IGNORECASE,
)
_ANALYST_MARKERS = re.compile(
    r"\b(brokerage|target price|buy rating|sell rating|downgrade|upgrade|analyst view|emkay|motilal|kotak securities|jefferies|morgan stanley|goldman sachs)\b",
    re.IGNORECASE,
)


def clean_html_text(raw: Optional[str]) -> str:
    """Strip HTML tags and collapse excessive whitespace."""
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    soup = BeautifulSoup(unescaped, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:2000]


def normalize_headline(headline: str) -> str:
    """Lowercase, strip punctuation/publisher suffixes, collapse spaces."""
    text = clean_html_text(headline).lower()
    # Drop trailing publisher attribution (e.g., " - Economic Times")
    text = re.sub(
        r"\s*[-|:]\s*(economic times|moneycontrol|business standard|mint|livemint|cnbc tv18|financial express|businessline|reuters|bloomberg)\s*$",
        "",
        text,
    )
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def compute_content_hash(headline: str) -> str:
    norm = normalize_headline(headline)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def headline_similarity(h1: str, h2: str) -> float:
    """Combine SequenceMatcher ratio and Jaccard token overlap."""
    n1 = normalize_headline(h1)
    n2 = normalize_headline(h2)
    if not n1 or not n2:
        return 0.0
    if n1 == n2:
        return 1.0
    seq_ratio = SequenceMatcher(None, n1, n2).ratio()
    t1 = set(n1.split())
    t2 = set(n2.split())
    union = t1 | t2
    jaccard = (len(t1 & t2) / len(union)) if union else 0.0
    return max(seq_ratio, 0.55 * seq_ratio + 0.45 * jaccard)


def classify_credibility(
    source_tier: str, headline: str, excerpt: str, base_score: Optional[float] = None
) -> Tuple[str, float, bool]:
    """
    Classify article credibility tier and whether it counts as verified.

    Returns: (final_tier, credibility_score, is_verified)
    """
    combined = f"{headline} {excerpt}"
    tier = source_tier or "established"
    is_verified = True

    if tier not in ("official", "regulatory"):
        if _UNVERIFIED_MARKERS.search(combined):
            tier = "unverified"
            is_verified = False
        elif _ANALYST_MARKERS.search(headline):
            tier = "analyst"

    tier_default = SOURCE_TIER_SCORES.get(tier, 0.5)
    score = tier_default if base_score is None else min(base_score, tier_default) if tier in ("unverified", "analyst") else base_score
    return tier, round(score, 3), is_verified


def find_duplicate_article(
    session: Session,
    headline: str,
    content_hash: str,
    threshold: Optional[float] = None,
    lookback_days: int = 7,
) -> Optional[NewsArticle]:
    """Return an existing canonical article if this story is a duplicate."""
    sim_threshold = threshold if threshold is not None else get_config().dedup_similarity_threshold

    exact = (
        session.query(NewsArticle)
        .filter(NewsArticle.content_hash == content_hash, NewsArticle.duplicate_of_id.is_(None))
        .first()
    )
    if exact:
        return exact

    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    recent = (
        session.query(NewsArticle)
        .filter(NewsArticle.collected_at >= cutoff, NewsArticle.duplicate_of_id.is_(None))
        .order_by(NewsArticle.collected_at.desc())
        .limit(300)
        .all()
    )
    for existing in recent:
        if headline_similarity(headline, existing.headline) >= sim_threshold:
            return existing
    return None


def ingest_articles(session: Session, raw_articles: List[Dict]) -> Dict:
    """
    Clean, classify, deduplicate, and store collected articles in the DB.
    Also returns matched Nifty 50 company mappings for downstream AI analysis.
    """
    companies_by_symbol = {
        c.nse_symbol: c for c in session.query(Company).all()
    }

    stored_new: List[Tuple[NewsArticle, List[Company]]] = []
    skipped_existing_url = 0
    marked_duplicates = 0
    unmatched = 0

    for raw in raw_articles:
        url = (raw.get("source_url") or "").strip()
        headline = clean_html_text(raw.get("headline", ""))
        excerpt = clean_html_text(raw.get("excerpt", ""))
        if not url or not headline:
            continue

        # Skip URL already stored
        if session.query(NewsArticle.article_id).filter_by(source_url=url).first():
            skipped_existing_url += 1
            continue

        matched_dicts = identify_companies(headline, excerpt)
        matched_companies = [
            companies_by_symbol[d["nse_symbol"]]
            for d in matched_dicts
            if d["nse_symbol"] in companies_by_symbol
        ]
        if not matched_companies:
            unmatched += 1
            continue

        content_hash = compute_content_hash(headline)
        dup = find_duplicate_article(session, headline, content_hash)
        final_tier, cred_score, is_verified = classify_credibility(
            raw.get("source_tier", "established"),
            headline,
            excerpt,
            base_score=raw.get("source_credibility"),
        )

        article = NewsArticle(
            headline=headline,
            source=raw.get("source", "Unknown"),
            source_tier=final_tier,
            source_credibility=cred_score,
            source_url=url,
            published_at=raw.get("published_at"),
            collected_at=utcnow(),
            excerpt=excerpt,
            content_hash=content_hash,
            duplicate_of_id=dup.article_id if dup else None,
            is_verified=is_verified,
        )
        session.add(article)
        session.flush()

        if dup:
            marked_duplicates += 1
        else:
            stored_new.append((article, matched_companies))

    session.commit()
    return {
        "new_canonical": len(stored_new),
        "duplicates_marked": marked_duplicates,
        "skipped_existing_url": skipped_existing_url,
        "unmatched_articles": unmatched,
        "pending_analysis": [
            {"article_id": art.article_id, "company_ids": [c.company_id for c in comps]}
            for art, comps in stored_new
        ],
    }
