"""
Flask Blueprint exposing the AI Market Intelligence dashboard pages and REST API.

Pages:
- GET /intelligence             -> AI Market Intelligence dashboard
- GET /intelligence/<symbol>    -> Individual stock intelligence page

API:
- GET  /api/intel/overview      -> Nifty snapshot + market stats + latest briefing
- GET  /api/intel/stocks        -> Filterable, sortable, paginated Nifty 50 table
- GET  /api/intel/stock/<sym>   -> Detailed stock view (metrics, news, history, rec)
- GET  /api/intel/news          -> Chronological filtered news intelligence feed
- GET  /api/intel/reports       -> Recent daily market reports
- GET  /api/intel/status        -> Last refresh runs, config summary, LLM availability
- POST /api/intel/refresh       -> Trigger news/full pipeline refresh
"""

from __future__ import annotations

import hmac
import os
from datetime import datetime, timedelta, timezone
from typing import List

from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import desc

from intelligence.company_mapper import get_all_sectors, get_company_by_ticker
from intelligence.config import RESEARCH_DISCLAIMER, get_config, is_production
from intelligence.database import (
    Company,
    InvestmentRecommendation,
    JobRunLog,
    MarketReport,
    NewsAnalysis,
    NewsArticle,
    StockMetric,
    _json_loads,
    check_database_health,
    get_session,
    init_db,
    recover_stale_jobs,
)
from intelligence.investment_engine import refresh_all_recommendations
from intelligence.market_data import (
    fetch_batch_price_snapshots,
    fetch_nifty_snapshot,
    fetch_price_history,
    is_indian_market_open,
    refresh_company_metrics,
)
from intelligence.market_report import generate_market_report
from intelligence.scheduler import run_full_refresh, run_news_pipeline
from intelligence.sentiment_engine import get_company_news_impact

intel_bp = Blueprint("intel", __name__)


def _ensure_ready():
    init_db()


@intel_bp.route("/intelligence")
def intelligence_page():
    _ensure_ready()
    return render_template("intelligence.html", disclaimer=RESEARCH_DISCLAIMER)


@intel_bp.route("/intelligence/<symbol>")
def stock_detail_page(symbol: str):
    _ensure_ready()
    comp = get_company_by_ticker(symbol)
    if not comp:
        return render_template("intelligence.html", disclaimer=RESEARCH_DISCLAIMER), 404
    return render_template(
        "stock_detail.html",
        symbol=comp["nse_symbol"],
        company_name=comp["company_name"],
        sector=comp["sector"],
        disclaimer=RESEARCH_DISCLAIMER,
    )


@intel_bp.route("/api/intel/overview")
def api_overview():
    _ensure_ready()
    session = get_session()
    try:
        nifty = fetch_nifty_snapshot()
        companies = session.query(Company).all()

        pos_count = 0
        neg_count = 0
        watch_count = 0
        hold_count = 0

        for c in companies:
            rec = (
                session.query(InvestmentRecommendation)
                .filter_by(company_id=c.company_id)
                .order_by(desc(InvestmentRecommendation.timestamp))
                .first()
            )
            if not rec:
                continue
            if rec.recommendation in ("STRONG BUY", "BUY"):
                pos_count += 1
            elif rec.recommendation in ("SELL", "REDUCE"):
                neg_count += 1
            elif rec.recommendation == "WATCH":
                watch_count += 1
            else:
                hold_count += 1

        report = (
            session.query(MarketReport)
            .order_by(desc(MarketReport.generated_at))
            .first()
        )
        total_canonical_articles = (
            session.query(NewsArticle)
            .filter(NewsArticle.duplicate_of_id.is_(None))
            .count()
        )
        article_count = (
            session.query(NewsArticle)
            .filter(
                NewsArticle.duplicate_of_id.is_(None),
                NewsArticle.is_verified.is_(True),
            )
            .count()
        )
        unverified_count = max(0, total_canonical_articles - article_count)
        last_job = (
            session.query(JobRunLog)
            .filter(JobRunLog.status == "completed")
            .order_by(desc(JobRunLog.finished_at))
            .first()
        )
        cfg = get_config()

        return jsonify(
            {
                "nifty": nifty,
                "market_open_ist": is_indian_market_open(),
                "total_companies": len(companies),
                "positive_stocks": pos_count,
                "negative_stocks": neg_count,
                "watch_stocks": watch_count,
                "hold_stocks": hold_count,
                "article_count": article_count,
                "total_canonical_articles": total_canonical_articles,
                "unverified_articles": unverified_count,
                "market_sentiment": report.market_sentiment if report else "Pending Data",
                "latest_report": report.to_dict() if report else None,
                "sectors": get_all_sectors(),
                "last_updated": last_job.finished_at.isoformat() if last_job and last_job.finished_at else None,
                "llm_configured": bool(cfg.gemini_api_key or cfg.openai_api_key),
                "llm_provider": cfg.llm_provider,
                "disclaimer": RESEARCH_DISCLAIMER,
            }
        )
    finally:
        session.close()


@intel_bp.route("/api/intel/stocks")
def api_stocks():
    _ensure_ready()
    session = get_session()
    try:
        search = (request.args.get("search") or "").strip().lower()
        sector = (request.args.get("sector") or "").strip()
        rec_filter = (request.args.get("recommendation") or "").strip().upper()
        sent_filter = (request.args.get("sentiment") or "").strip().lower()
        sort_by = (request.args.get("sort_by") or "overall_score").strip()
        sort_dir = (request.args.get("sort_dir") or "desc").strip().lower()
        page = max(1, int(request.args.get("page", 1)))
        per_page = min(50, max(5, int(request.args.get("per_page", 15))))

        companies = session.query(Company).order_by(Company.nse_symbol).all()
        rows: List[dict] = []

        # Collect DB metrics first; fetch fast batched live/cached prices for any missing tickers
        metrics_by_cid = {}
        missing_tickers: List[str] = []
        for c in companies:
            metric = (
                session.query(StockMetric)
                .filter_by(company_id=c.company_id)
                .order_by(desc(StockMetric.timestamp))
                .first()
            )
            metrics_by_cid[c.company_id] = metric
            if metric is None or metric.price is None:
                missing_tickers.append(c.ticker)

        batch_prices = fetch_batch_price_snapshots(missing_tickers) if missing_tickers else {}

        for c in companies:
            if search and search not in c.company_name.lower() and search not in c.nse_symbol.lower():
                continue
            if sector and c.sector != sector:
                continue

            metric = metrics_by_cid.get(c.company_id)
            snap = batch_prices.get(c.ticker, {})
            rec = (
                session.query(InvestmentRecommendation)
                .filter_by(company_id=c.company_id)
                .order_by(desc(InvestmentRecommendation.timestamp))
                .first()
            )
            ni = get_company_news_impact(session, c.company_id)

            tech = _json_loads(metric.technical_indicators_json, {}) if metric else {}
            fund = _json_loads(metric.fundamental_indicators_json, {}) if metric else {}

            rec_label = rec.recommendation if rec else "WATCH"
            sent_label = ni["sentiment_label"]

            if rec_filter and rec_label != rec_filter:
                continue
            if sent_filter and sent_filter not in sent_label.lower():
                continue

            display_price = metric.price if (metric and metric.price is not None) else snap.get("price")
            display_chg = metric.daily_change_pct if (metric and metric.daily_change_pct is not None) else snap.get("daily_change_pct")
            display_freshness = metric.data_freshness if (metric and metric.price is not None) else snap.get("data_freshness", "unavailable")

            rows.append(
                {
                    "company_id": c.company_id,
                    "company_name": c.company_name,
                    "nse_symbol": c.nse_symbol,
                    "ticker": c.ticker,
                    "sector": c.sector,
                    "industry": c.industry,
                    "price": display_price,
                    "daily_change_pct": display_chg,
                    "data_freshness": display_freshness,
                    "news_impact_score": ni["news_impact_score"],
                    "news_sentiment": sent_label,
                    "article_count": ni["article_count"],
                    "fundamental_outlook": fund.get("fundamental_outlook", "Insufficient Data"),
                    "fundamental_score": fund.get("fundamental_score", 50.0),
                    "technical_outlook": tech.get("technical_outlook", "Neutral"),
                    "technical_score": tech.get("technical_score", 50.0),
                    "recommendation": rec_label,
                    "overall_score": round(rec.overall_score, 2) if rec else 50.0,
                    "confidence": round(rec.confidence, 3) if rec else 0.0,
                    "risk_override_applied": rec.risk_override_applied if rec else False,
                    "last_updated": rec.timestamp.isoformat() if rec and rec.timestamp else None,
                }
            )

        reverse = sort_dir != "asc"
        valid_sort_keys = {
            "overall_score",
            "news_impact_score",
            "fundamental_score",
            "technical_score",
            "daily_change_pct",
            "price",
            "company_name",
            "nse_symbol",
        }
        key_name = sort_by if sort_by in valid_sort_keys else "overall_score"
        rows.sort(
            key=lambda r: (r[key_name] is not None, r[key_name] if r[key_name] is not None else (-1e9 if reverse else 1e9)),
            reverse=reverse,
        )

        total = len(rows)
        start = (page - 1) * per_page
        paginated = rows[start : start + per_page]

        return jsonify(
            {
                "items": paginated,
                "total": total,
                "page": page,
                "per_page": per_page,
                "total_pages": max(1, (total + per_page - 1) // per_page),
                "disclaimer": RESEARCH_DISCLAIMER,
            }
        )
    finally:
        session.close()


@intel_bp.route("/api/intel/stock/<symbol>")
def api_stock_detail(symbol: str):
    _ensure_ready()
    session = get_session()
    try:
        meta = get_company_by_ticker(symbol)
        if not meta:
            return jsonify({"error": f"Unknown Nifty 50 symbol: {symbol}"}), 404

        company = session.query(Company).filter_by(ticker=meta["ticker"]).first()
        if not company:
            return jsonify({"error": "Company not initialized in DB"}), 404

        # On-demand metric refresh if no cached metric exists yet
        metric = (
            session.query(StockMetric)
            .filter_by(company_id=company.company_id)
            .order_by(desc(StockMetric.timestamp))
            .first()
        )
        if not metric and request.args.get("autofetch", "true").lower() == "true":
            metric = refresh_company_metrics(session, company, force=False)

        ni = get_company_news_impact(session, company.company_id)

        rec_history = (
            session.query(InvestmentRecommendation)
            .filter_by(company_id=company.company_id)
            .order_by(desc(InvestmentRecommendation.timestamp))
            .limit(20)
            .all()
        )

        # Fetch news analyses joined with articles
        news_rows = (
            session.query(NewsAnalysis)
            .join(NewsArticle, NewsAnalysis.article_id == NewsArticle.article_id)
            .filter(
                NewsAnalysis.company_id == company.company_id,
                NewsArticle.duplicate_of_id.is_(None),
            )
            .order_by(desc(NewsArticle.published_at))
            .limit(25)
            .all()
        )

        # Price chart series (6mo)
        df_hist, chart_freshness = fetch_price_history(company.ticker, period="6mo")
        price_series = []
        if df_hist is not None and not df_hist.empty:
            for idx, row in df_hist.iterrows():
                price_series.append(
                    {
                        "date": idx.strftime("%Y-%m-%d"),
                        "close": round(float(row["Close"]), 2),
                    }
                )

        # Sentiment history (ordered oldest -> newest for chart)
        sent_history = [
            {
                "date": r.article.published_at.strftime("%Y-%m-%d") if r.article and r.article.published_at else r.analyzed_at.strftime("%Y-%m-%d"),
                "score": round(float(r.sentiment_score), 3),
                "headline": r.article.headline if r.article else "",
            }
            for r in reversed(news_rows)
        ]

        return jsonify(
            {
                "company": company.to_dict(),
                "metric": metric.to_dict() if metric else None,
                "news_impact": ni,
                "latest_recommendation": rec_history[0].to_dict() if rec_history else None,
                "recommendation_history": [r.to_dict() for r in rec_history],
                "news": [r.to_dict(include_article=True) for r in news_rows],
                "price_series": price_series,
                "price_series_freshness": chart_freshness,
                "sentiment_history": sent_history,
                "disclaimer": RESEARCH_DISCLAIMER,
            }
        )
    finally:
        session.close()


@intel_bp.route("/api/intel/news")
def api_news_feed():
    _ensure_ready()
    session = get_session()
    try:
        sentiment = (request.args.get("sentiment") or "").strip().lower()
        impact = (request.args.get("impact") or "").strip().lower()
        symbol = (request.args.get("symbol") or "").strip().upper()
        sector = (request.args.get("sector") or "").strip()
        days = int(request.args.get("days", 30))
        limit = min(100, max(5, int(request.args.get("limit", 40))))

        cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, days))
        query = (
            session.query(NewsAnalysis)
            .join(NewsArticle, NewsAnalysis.article_id == NewsArticle.article_id)
            .join(Company, NewsAnalysis.company_id == Company.company_id)
            .filter(
                NewsArticle.duplicate_of_id.is_(None),
                NewsArticle.collected_at >= cutoff,
            )
        )
        if symbol:
            query = query.filter(Company.nse_symbol == symbol)
        if sector:
            query = query.filter(Company.sector == sector)
        if sentiment == "positive":
            query = query.filter(NewsAnalysis.sentiment.in_(["Positive", "Strongly Positive"]))
        elif sentiment == "negative":
            query = query.filter(NewsAnalysis.sentiment.in_(["Negative", "Strongly Negative"]))
        elif sentiment == "neutral":
            query = query.filter(NewsAnalysis.sentiment == "Neutral")
        if impact == "high":
            query = query.filter(NewsAnalysis.impact_magnitude.in_(["High", "Material"]))

        rows = query.order_by(desc(NewsArticle.published_at), desc(NewsArticle.collected_at)).limit(limit).all()
        return jsonify(
            {
                "items": [r.to_dict(include_article=True, include_company=True) for r in rows],
                "total": len(rows),
                "disclaimer": RESEARCH_DISCLAIMER,
            }
        )
    finally:
        session.close()


@intel_bp.route("/api/intel/reports")
def api_reports():
    _ensure_ready()
    session = get_session()
    try:
        reports = (
            session.query(MarketReport)
            .order_by(desc(MarketReport.generated_at))
            .limit(10)
            .all()
        )
        return jsonify({"items": [r.to_dict() for r in reports], "disclaimer": RESEARCH_DISCLAIMER})
    finally:
        session.close()


@intel_bp.route("/api/intel/health")
def api_health():
    """Database connection health check & production readiness probe."""
    health = check_database_health()
    cfg = get_config()
    stale_recovered = 0
    if health["ok"]:
        try:
            init_db()
            s = get_session()
            try:
                stale_recovered = recover_stale_jobs(s)
            finally:
                s.close()
        except Exception as exc:
            health["ok"] = False
            health["error"] = str(exc)

    status_code = 200 if health["ok"] else 503
    return (
        jsonify(
            {
                "status": "ok" if health["ok"] else "degraded",
                "database": health,
                "production": is_production(),
                "auth_configured": bool(cfg.cron_secret),
                "llm_configured": bool(cfg.gemini_api_key or cfg.openai_api_key),
                "stale_jobs_recovered": stale_recovered,
            }
        ),
        status_code,
    )


@intel_bp.route("/api/intel/backtest")
def api_backtest():
    """Return point-in-time historical evaluation of stored recommendations."""
    _ensure_ready()
    session = get_session()
    try:
        from intelligence.backtest import evaluate_recommendation_history

        rows = (
            session.query(InvestmentRecommendation, Company)
            .join(Company, InvestmentRecommendation.company_id == Company.company_id)
            .order_by(InvestmentRecommendation.timestamp.asc())
            .all()
        )
        rec_dicts = [
            {
                "ticker": c.ticker,
                "date": r.timestamp.strftime("%Y-%m-%d"),
                "recommendation": r.recommendation,
            }
            for r, c in rows
            if r.timestamp is not None
        ]
        if not rec_dicts:
            return jsonify(
                {
                    "evaluated_count": 0,
                    "horizons": {},
                    "transition_count": 0,
                    "estimated_turnover": 0.0,
                    "tx_cost_bps": 15.0,
                    "by_regime": {},
                    "disclaimer": RESEARCH_DISCLAIMER,
                }
            )

        unique_tickers = list({r["ticker"] for r in rec_dicts})
        stock_prices = {}
        for t in unique_tickers:
            df_p, _ = fetch_price_history(t, period="1y")
            if df_p is not None and not df_p.empty:
                stock_prices[t] = df_p["Close"]
        df_b, _ = fetch_price_history("^NSEI", period="1y")
        bench_s = df_b["Close"] if (df_b is not None and not df_b.empty) else None
        result = evaluate_recommendation_history(
            rec_dicts,
            stock_prices=stock_prices,
            benchmark_prices=bench_s,
            tx_cost_bps=float(request.args.get("tx_cost_bps", 15.0)),
        )
        result["disclaimer"] = RESEARCH_DISCLAIMER
        return jsonify(result)
    finally:
        session.close()


@intel_bp.route("/api/intel/status")
def api_status():
    _ensure_ready()
    session = get_session()
    try:
        stale_recovered = recover_stale_jobs(session)
        cfg = get_config()
        runs = session.query(JobRunLog).order_by(desc(JobRunLog.started_at)).limit(10).all()
        return jsonify(
            {
                "market_open_ist": is_indian_market_open(),
                "production": is_production(),
                "auth_configured": bool(cfg.cron_secret),
                "llm_provider": cfg.llm_provider,
                "gemini_configured": bool(cfg.gemini_api_key),
                "gemini_model": cfg.gemini_model,
                "openai_configured": bool(cfg.openai_api_key),
                "stale_jobs_recovered": stale_recovered,
                "news_weights": cfg.news_weights.normalized(),
                "investment_weights": cfg.investment_weights.normalized(),
                "recent_jobs": [
                    {
                        "run_id": r.run_id,
                        "job_name": r.job_name,
                        "status": r.status,
                        "started_at": r.started_at.isoformat() if r.started_at else None,
                        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                        "details": _json_loads(r.details_json, {}),
                    }
                    for r in runs
                ],
                "disclaimer": RESEARCH_DISCLAIMER,
            }
        )
    finally:
        session.close()


@intel_bp.route("/api/intel/refresh", methods=["POST"])
def api_refresh():
    """
    Trigger news ingestion, market refresh, recommendations, or briefing.
    Authentication via INTEL_CRON_SECRET is mandatory (constant-time compare).
    """
    expected_secret = get_config().cron_secret
    if not expected_secret:
        return (
            jsonify(
                {
                    "error": "Refresh endpoint disabled: INTEL_CRON_SECRET is not configured."
                }
            ),
            503,
        )

    auth_header = request.headers.get("Authorization", "")
    bearer_token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
    provided = (request.headers.get("X-Cron-Secret", "") or bearer_token).strip()
    if not provided or not hmac.compare_digest(provided, expected_secret):
        return jsonify({"error": "Unauthorized"}), 401

    _ensure_ready()
    body = request.get_json(silent=True) or {}
    mode = (body.get("mode") or "news").lower()
    tickers = body.get("tickers") or None

    try:
        if mode == "full":
            result = run_full_refresh(tickers=tickers, force_market=bool(body.get("force_market", False)))
        elif mode == "news":
            result = run_news_pipeline()
            s = get_session()
            try:
                nifty = fetch_nifty_snapshot()
                rec_res = refresh_all_recommendations(s, nifty_snapshot=nifty, use_llm_explanations=False)
                report = generate_market_report(s, use_llm=True)
                result["recommendations"] = rec_res
                result["report_id"] = report.report_id
            finally:
                s.close()
        elif mode == "report":
            s = get_session()
            try:
                report = generate_market_report(s, use_llm=True)
                result = {"report_id": report.report_id}
            finally:
                s.close()
        else:
            return jsonify({"error": f"Unknown mode: {mode}"}), 400
        return jsonify({"ok": True, "result": result})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
