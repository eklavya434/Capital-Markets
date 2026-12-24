"""
Automated financial news collector using public RSS feeds from reliable
Indian business publications and regulatory sources (RBI, SEBI).

Uses standard-library xml.etree.ElementTree so no extra C-extension parser
is required, with timeouts, retries, polite User-Agent, and graceful per-feed
failure isolation.
"""

from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional

import requests

from intelligence.config import DEFAULT_RSS_SOURCES, RSSSource, get_config

logger = logging.getLogger(__name__)


def _parse_pub_date(raw: Optional[str]) -> Optional[datetime]:
    """Parse RFC 2822 / ISO 8601 publication timestamps into UTC datetime."""
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    # Fallback ISO parsing
    try:
        iso = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _text_of(elem: Optional[ET.Element]) -> str:
    if elem is None or elem.text is None:
        return ""
    return elem.text.strip()


def parse_rss_xml(xml_bytes: bytes, source: RSSSource, limit: int = 25) -> List[Dict]:
    """Parse RSS 2.0 or Atom XML bytes into normalized article dictionaries."""
    items: List[Dict] = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        logger.warning("XML parse error for %s: %s", source.name, exc)
        return items

    # RSS 2.0 <item>
    rss_items = root.findall(".//item")
    if rss_items:
        for item in rss_items[:limit]:
            title = _text_of(item.find("title"))
            link = _text_of(item.find("link"))
            desc = _text_of(item.find("description"))
            pub_raw = _text_of(item.find("pubDate"))
            if not title or not link:
                continue
            items.append(
                {
                    "headline": title,
                    "source": source.name,
                    "source_tier": source.source_tier,
                    "source_credibility": source.credibility_score,
                    "source_url": link,
                    "published_at": _parse_pub_date(pub_raw),
                    "excerpt": desc,
                }
            )
        return items

    # Atom <entry>
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    atom_entries = root.findall(".//atom:entry", ns) or root.findall(".//entry")
    for entry in atom_entries[:limit]:
        title = _text_of(entry.find("atom:title", ns)) or _text_of(entry.find("title"))
        link_el = entry.find("atom:link", ns)
        if link_el is None:
            link_el = entry.find("link")
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        summary = (
            _text_of(entry.find("atom:summary", ns))
            or _text_of(entry.find("summary"))
            or _text_of(entry.find("atom:content", ns))
            or _text_of(entry.find("content"))
        )
        pub_raw = (
            _text_of(entry.find("atom:updated", ns))
            or _text_of(entry.find("updated"))
            or _text_of(entry.find("atom:published", ns))
            or _text_of(entry.find("published"))
        )
        if not title or not link:
            continue
        items.append(
            {
                "headline": title,
                "source": source.name,
                "source_tier": source.source_tier,
                "source_credibility": source.credibility_score,
                "source_url": link,
                "published_at": _parse_pub_date(pub_raw),
                "excerpt": summary,
            }
        )
    return items


def fetch_source(
    source: RSSSource,
    timeout: Optional[int] = None,
    retries: int = 2,
    max_items: Optional[int] = None,
) -> tuple[List[Dict], Optional[str]]:
    """Fetch and parse a single RSS feed with retry backoff."""
    cfg = get_config()
    req_timeout = timeout or cfg.request_timeout_seconds
    limit = max_items or cfg.max_articles_per_source
    headers = {
        "User-Agent": cfg.user_agent,
        "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    }

    last_err: Optional[str] = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(source.url, headers=headers, timeout=req_timeout)
            if resp.status_code == 200 and resp.content:
                return parse_rss_xml(resp.content, source, limit=limit), None
            last_err = f"HTTP {resp.status_code}"
        except requests.RequestException as exc:
            last_err = str(exc)
        if attempt < retries:
            time.sleep(0.5 * (attempt + 1))
    logger.warning("Failed fetching %s: %s", source.name, last_err)
    return [], last_err


def collect_latest_news(
    sources: Optional[List[RSSSource]] = None,
    max_items_per_source: Optional[int] = None,
) -> Dict:
    """
    Collect latest articles across all approved RSS sources.

    Returns a dict containing raw articles and per-source status telemetry so
    failures are transparent rather than silently swallowed.
    """
    active_sources = sources if sources is not None else DEFAULT_RSS_SOURCES
    articles: List[Dict] = []
    source_status: List[Dict] = []

    for src in active_sources:
        items, err = fetch_source(src, max_items=max_items_per_source)
        articles.extend(items)
        source_status.append(
            {
                "source": src.name,
                "tier": src.source_tier,
                "count": len(items),
                "ok": err is None,
                "error": err,
            }
        )

    return {
        "articles": articles,
        "source_status": source_status,
        "collected_at": datetime.now(timezone.utc).isoformat(),
    }
