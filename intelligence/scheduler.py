"""
Automated pipeline orchestration & scheduling helper.

Can be executed via:
- CLI:        python -m intelligence.scheduler --job full
- Cron / GH:  POST /api/intel/refresh (protected by INTEL_CRON_SECRET if set)
- Local dev:  optional background timer

Accounts for Indian market hours, weekends, and NSE holidays.
"""

from __future__ import annotations

import argparse
import logging
from typing import Dict, List, Optional

from intelligence.ai_news_analyzer import analyze_pending_articles
from intelligence.database import JobRunLog, _json_dumps, get_session, init_db, utcnow
from intelligence.investment_engine import refresh_all_recommendations
from intelligence.market_data import (
    fetch_nifty_snapshot,
    is_indian_market_open,
    refresh_batch_metrics,
)
from intelligence.market_report import generate_market_report
from intelligence.news_collector import collect_latest_news
from intelligence.news_processor import ingest_articles

logger = logging.getLogger(__name__)


def run_news_pipeline(database_url: Optional[str] = None) -> Dict:
    """Collect, clean, deduplicate, store, and AI-analyze latest Nifty 50 news."""
    init_db(database_url)
    session = get_session(database_url)
    run_log = JobRunLog(job_name="news_pipeline", started_at=utcnow(), status="running")
    session.add(run_log)
    session.commit()

    try:
        collected = collect_latest_news()
        ingested = ingest_articles(session, collected["articles"])
        analyzed_count = analyze_pending_articles(session, ingested["pending_analysis"])
        result = {
            "sources_checked": len(collected["source_status"]),
            "sources_ok": sum(1 for s in collected["source_status"] if s["ok"]),
            "raw_articles_fetched": len(collected["articles"]),
            "new_canonical": ingested["new_canonical"],
            "duplicates_marked": ingested["duplicates_marked"],
            "skipped_existing_url": ingested["skipped_existing_url"],
            "unmatched_articles": ingested["unmatched_articles"],
            "analyses_created": analyzed_count,
            "source_status": collected["source_status"],
        }
        run_log.status = "completed"
        run_log.finished_at = utcnow()
        run_log.details_json = _json_dumps(result)
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        run_log.status = "failed"
        run_log.finished_at = utcnow()
        run_log.details_json = _json_dumps({"error": str(exc)})
        session.add(run_log)
        session.commit()
        raise
    finally:
        session.close()


def run_full_refresh(
    database_url: Optional[str] = None,
    tickers: Optional[List[str]] = None,
    force_market: bool = False,
    use_llm_report: bool = True,
    use_llm_explanations: bool = False,
) -> Dict:
    """
    Execute the complete end-to-end intelligence workflow:
    1. News collection + dedup + Gemini extraction
    2. Market data + technicals + fundamentals refresh
    3. Weighted sentiment + investment recommendations (append-only)
    4. Daily Nifty 50 market report
    """
    init_db(database_url)
    news_res = run_news_pipeline(database_url)

    session = get_session(database_url)
    run_log = JobRunLog(job_name="full_refresh", started_at=utcnow(), status="running")
    session.add(run_log)
    session.commit()

    try:
        nifty = fetch_nifty_snapshot()
        market_res = refresh_batch_metrics(session, tickers=tickers, force=force_market)
        rec_res = refresh_all_recommendations(
            session,
            nifty_snapshot=nifty,
            use_llm_explanations=use_llm_explanations,
        )
        report = generate_market_report(session, use_llm=use_llm_report)
        result = {
            "market_open_ist": is_indian_market_open(),
            "nifty": nifty,
            "news": {
                k: news_res[k]
                for k in (
                    "sources_ok",
                    "sources_checked",
                    "new_canonical",
                    "duplicates_marked",
                    "analyses_created",
                )
            },
            "market_data": market_res,
            "recommendations": rec_res,
            "report_id": report.report_id,
        }
        run_log.status = "completed"
        run_log.finished_at = utcnow()
        run_log.details_json = _json_dumps(result)
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        run_log.status = "failed"
        run_log.finished_at = utcnow()
        run_log.details_json = _json_dumps({"error": str(exc)})
        session.add(run_log)
        session.commit()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Nifty 50 AI Intelligence Pipeline Runner")
    parser.add_argument("--job", choices=["news", "full", "report"], default="full")
    parser.add_argument("--tickers", default="", help="Optional comma-separated NSE symbols")
    parser.add_argument("--force-market", action="store_true")
    args = parser.parse_args()

    ticker_list = [t.strip() for t in args.tickers.split(",") if t.strip()] or None
    if args.job == "news":
        print(run_news_pipeline())
    elif args.job == "report":
        init_db()
        s = get_session()
        try:
            r = generate_market_report(s, use_llm=True)
            print(r.to_dict())
        finally:
            s.close()
    else:
        print(run_full_refresh(tickers=ticker_list, force_market=args.force_market))
