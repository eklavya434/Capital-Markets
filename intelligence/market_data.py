"""
Market data integration powered by yfinance (free, delayed/EOD NSE data).

Key principles:
- Never fabricates missing values; unavailable metrics remain None.
- Explicitly labels data_freshness ("delayed" during IST trading hours,
  "end_of_day" outside market hours, or "cached_csv_eod" when falling back
  to the repo's local historical CSV cache).
- Respects API rate limits via DB caching (market_cache_minutes).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import pandas as pd
import yfinance as yf
from sqlalchemy.orm import Session

from intelligence.config import BASE_DIR, NSE_HOLIDAYS_2026, get_config
from intelligence.database import Company, StockMetric, _json_dumps, utcnow
from intelligence.fundamental_analysis import extract_fundamentals
from intelligence.technical_analysis import compute_technicals

logger = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))


def is_indian_market_open(now_utc: Optional[datetime] = None) -> bool:
    """Return True if NSE cash market is currently open (Mon-Fri, 09:15-15:30 IST, non-holiday)."""
    dt_utc = now_utc or datetime.now(timezone.utc)
    dt_ist = dt_utc.astimezone(IST)
    if dt_ist.weekday() >= 5:
        return False
    if dt_ist.strftime("%Y-%m-%d") in NSE_HOLIDAYS_2026:
        return False
    minutes = dt_ist.hour * 60 + dt_ist.minute
    return (9 * 60 + 15) <= minutes <= (15 * 60 + 30)


def _safe_float(val) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if pd.isna(f):
            return None
        return round(f, 4)
    except (TypeError, ValueError):
        return None


def _load_local_csv_history(ticker: str) -> Optional[pd.DataFrame]:
    """Fallback to existing local CSV files in data/ when yfinance is unreachable."""
    symbol = ticker.split(".")[0].lower()
    if ticker == "^NSEI":
        symbol = "nsei"
    path = os.path.join(BASE_DIR, "data", f"{symbol}.csv")
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_csv(path)
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.sort_values("Date").set_index("Date")
        if "Close" in df.columns:
            df["Close"] = pd.to_numeric(df["Close"], errors="coerce")
            return df.dropna(subset=["Close"])
    except Exception as exc:
        logger.warning("Local CSV fallback failed for %s: %s", ticker, exc)
    return None


def _compute_return_pct(series: pd.Series, periods: int) -> Optional[float]:
    if series is None or len(series) <= periods:
        return None
    latest = float(series.iloc[-1])
    prior = float(series.iloc[-(periods + 1)])
    if prior == 0:
        return None
    return round(((latest - prior) / prior) * 100.0, 2)


def fetch_price_history(ticker: str, period: str = "1y") -> tuple[Optional[pd.DataFrame], str]:
    """
    Fetch OHLCV price history from yfinance with graceful local CSV fallback.
    Returns (dataframe, data_freshness_label).
    """
    try:
        df = yf.download(ticker, period=period, auto_adjust=False, progress=False, threads=False)
        if df is not None and not df.empty:
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [col[0] for col in df.columns]
            df = df.dropna(subset=["Close"]).sort_index()
            freshness = "delayed" if is_indian_market_open() else "end_of_day"
            return df, freshness
    except Exception as exc:
        logger.warning("yfinance history failed for %s: %s", ticker, exc)

    fallback_df = _load_local_csv_history(ticker)
    if fallback_df is not None and not fallback_df.empty:
        return fallback_df.tail(260), "cached_csv_eod"
    return None, "unavailable"


def fetch_nifty_snapshot() -> Dict:
    """Return latest Nifty 50 index snapshot (^NSEI) with freshness label."""
    df, freshness = fetch_price_history("^NSEI", period="3mo")
    if df is None or df.empty:
        return {
            "ticker": "^NSEI",
            "price": None,
            "prev_close": None,
            "daily_change_pct": None,
            "weekly_change_pct": None,
            "monthly_change_pct": None,
            "data_freshness": "unavailable",
            "timestamp": utcnow().isoformat(),
        }
    closes = df["Close"]
    latest = _safe_float(closes.iloc[-1])
    prev = _safe_float(closes.iloc[-2]) if len(closes) >= 2 else None
    return {
        "ticker": "^NSEI",
        "price": round(latest, 2) if latest is not None else None,
        "prev_close": round(prev, 2) if prev is not None else None,
        "daily_change_pct": _compute_return_pct(closes, 1),
        "weekly_change_pct": _compute_return_pct(closes, 5),
        "monthly_change_pct": _compute_return_pct(closes, 21),
        "data_freshness": freshness,
        "timestamp": utcnow().isoformat(),
    }


def refresh_company_metrics(
    session: Session,
    company: Company,
    force: bool = False,
) -> Optional[StockMetric]:
    """
    Fetch and store price, technicals, and fundamentals for one company.
    Skips network calls if a fresh cached row exists (within market_cache_minutes).
    """
    cfg = get_config()
    if not force:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=cfg.market_cache_minutes)
        latest_cached = (
            session.query(StockMetric)
            .filter(StockMetric.company_id == company.company_id, StockMetric.timestamp >= cutoff)
            .order_by(StockMetric.timestamp.desc())
            .first()
        )
        if latest_cached:
            return latest_cached

    df, freshness = fetch_price_history(company.ticker, period="1y")
    if df is None or df.empty:
        return None

    closes = df["Close"]
    price = _safe_float(closes.iloc[-1])
    prev_close = _safe_float(closes.iloc[-2]) if len(closes) >= 2 else None
    volume = _safe_float(df["Volume"].iloc[-1]) if "Volume" in df.columns else None
    high_52w = _safe_float(df["High"].tail(252).max()) if "High" in df.columns else _safe_float(closes.tail(252).max())
    low_52w = _safe_float(df["Low"].tail(252).min()) if "Low" in df.columns else _safe_float(closes.tail(252).min())

    technicals = compute_technicals(df)

    # Fetch fundamentals from yfinance.Ticker().info (graceful if unavailable)
    info: dict = {}
    if freshness != "cached_csv_eod":
        try:
            info = yf.Ticker(company.ticker).info or {}
        except Exception as exc:
            logger.warning("yfinance fundamentals failed for %s: %s", company.ticker, exc)
            info = {}
    fundamentals = extract_fundamentals(info, sector=company.sector)

    metric = StockMetric(
        company_id=company.company_id,
        timestamp=utcnow(),
        data_freshness=freshness,
        price=round(price, 2) if price is not None else None,
        prev_close=round(prev_close, 2) if prev_close is not None else None,
        daily_change_pct=_compute_return_pct(closes, 1),
        weekly_change_pct=_compute_return_pct(closes, 5),
        monthly_change_pct=_compute_return_pct(closes, 21),
        high_52w=round(high_52w, 2) if high_52w is not None else None,
        low_52w=round(low_52w, 2) if low_52w is not None else None,
        volume=volume,
        technical_indicators_json=_json_dumps(technicals),
        fundamental_indicators_json=_json_dumps(fundamentals),
    )
    session.add(metric)
    session.commit()
    return metric


def refresh_batch_metrics(
    session: Session,
    tickers: Optional[List[str]] = None,
    force: bool = False,
) -> Dict:
    """Refresh market metrics for selected tickers (defaults to all Nifty 50)."""
    query = session.query(Company)
    if tickers:
        norm = [t.upper() if t.upper().endswith(".NS") else f"{t.upper()}.NS" for t in tickers]
        query = query.filter(Company.ticker.in_(norm))
    companies = query.order_by(Company.nse_symbol).all()

    updated = 0
    failed: List[str] = []
    for comp in companies:
        m = refresh_company_metrics(session, comp, force=force)
        if m is not None:
            updated += 1
        else:
            failed.append(comp.nse_symbol)
    return {"updated": updated, "failed": failed, "total": len(companies)}


def get_latest_metric(session: Session, company_id: int) -> Optional[StockMetric]:
    return (
        session.query(StockMetric)
        .filter(StockMetric.company_id == company_id)
        .order_by(StockMetric.timestamp.desc())
        .first()
    )


# In-memory TTL cache for fast batched Nifty 50 price snapshots
_BATCH_PRICE_CACHE: Dict = {"ts": None, "data": {}}


def fetch_batch_price_snapshots(tickers: List[str], cache_minutes: Optional[int] = None) -> Dict[str, Dict]:
    """
    Fetch latest price + daily % change for many tickers in a single batched
    yfinance.download() call, with in-memory TTL caching and local CSV fallback.
    Never fabricates missing prices.
    """
    if not tickers:
        return {}
    cfg = get_config()
    ttl = timedelta(minutes=cache_minutes if cache_minutes is not None else cfg.market_cache_minutes)
    now = datetime.now(timezone.utc)

    cache_ts = _BATCH_PRICE_CACHE.get("ts")
    cached_data: Dict[str, Dict] = _BATCH_PRICE_CACHE.get("data", {})
    if cache_ts and (now - cache_ts) < ttl and all(t in cached_data for t in tickers):
        return {t: cached_data[t] for t in tickers if t in cached_data}

    results: Dict[str, Dict] = dict(cached_data)
    freshness = "delayed" if is_indian_market_open(now) else "end_of_day"

    try:
        df_all = yf.download(
            tickers,
            period="5d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
        if df_all is not None and not df_all.empty:
            for t in tickers:
                try:
                    sub = df_all[t] if (len(tickers) > 1 and isinstance(df_all.columns, pd.MultiIndex) and t in df_all.columns.get_level_values(0)) else df_all
                    if isinstance(sub.columns, pd.MultiIndex):
                        sub.columns = [c[0] for c in sub.columns]
                    closes = pd.to_numeric(sub["Close"], errors="coerce").dropna() if "Close" in sub.columns else pd.Series(dtype=float)
                    if not closes.empty:
                        price = round(float(closes.iloc[-1]), 2)
                        prev = round(float(closes.iloc[-2]), 2) if len(closes) >= 2 else None
                        chg = round(((price - prev) / prev) * 100.0, 2) if (prev and prev != 0) else None
                        results[t] = {
                            "price": price,
                            "prev_close": prev,
                            "daily_change_pct": chg,
                            "data_freshness": freshness,
                        }
                except Exception:
                    continue
    except Exception as exc:
        logger.warning("Batched yfinance price download failed: %s", exc)

    # Fallback to local CSV cache for any ticker still missing
    for t in tickers:
        if t not in results or results[t].get("price") is None:
            fb = _load_local_csv_history(t)
            if fb is not None and not fb.empty:
                closes = fb["Close"]
                price = round(float(closes.iloc[-1]), 2)
                prev = round(float(closes.iloc[-2]), 2) if len(closes) >= 2 else None
                chg = round(((price - prev) / prev) * 100.0, 2) if (prev and prev != 0) else None
                results[t] = {
                    "price": price,
                    "prev_close": prev,
                    "daily_change_pct": chg,
                    "data_freshness": "cached_csv_eod",
                }

    _BATCH_PRICE_CACHE["ts"] = now
    _BATCH_PRICE_CACHE["data"] = results
    return {t: results[t] for t in tickers if t in results}
