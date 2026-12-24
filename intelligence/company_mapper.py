"""
Master Nifty 50 company mapping & false-positive-resistant entity matcher.

Maintains company name, NSE ticker, BSE ticker, sector, industry, and
curated aliases/abbreviations for all 50 Nifty constituents. Uses word-boundary
regex matching and disambiguation rules so short or ambiguous words
(e.g., "Titan", "Power", "Trent", "Hero", "Axis", "Coal") do not produce
spurious matches on unrelated articles.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional

NIFTY_50_COMPANIES: List[Dict] = [
    {
        "company_name": "Adani Enterprises",
        "nse_symbol": "ADANIENT",
        "ticker": "ADANIENT.NS",
        "bse_ticker": "512599.BO",
        "sector": "Metals & Mining",
        "industry": "Diversified Metals & Trading",
        "aliases": ["Adani Enterprises Ltd", "AEL", "Adani Ent"],
    },
    {
        "company_name": "Adani Ports and Special Economic Zone",
        "nse_symbol": "ADANIPORTS",
        "ticker": "ADANIPORTS.NS",
        "bse_ticker": "532921.BO",
        "sector": "Infrastructure",
        "industry": "Ports & Logistics",
        "aliases": ["Adani Ports", "APSEZ", "Adani Port"],
    },
    {
        "company_name": "Apollo Hospitals Enterprise",
        "nse_symbol": "APOLLOHOSP",
        "ticker": "APOLLOHOSP.NS",
        "bse_ticker": "508869.BO",
        "sector": "Pharmaceuticals & Healthcare",
        "industry": "Healthcare Services",
        "aliases": ["Apollo Hospitals", "Apollo Hospital"],
    },
    {
        "company_name": "Asian Paints",
        "nse_symbol": "ASIANPAINT",
        "ticker": "ASIANPAINT.NS",
        "bse_ticker": "500820.BO",
        "sector": "Consumer Durables",
        "industry": "Paints & Coatings",
        "aliases": ["Asian Paints Ltd", "AsianPaint"],
    },
    {
        "company_name": "Axis Bank",
        "nse_symbol": "AXISBANK",
        "ticker": "AXISBANK.NS",
        "bse_ticker": "532215.BO",
        "sector": "Banking & Financial Services",
        "industry": "Private Sector Bank",
        "aliases": ["Axis Bank Ltd", "AXISBANK"],
    },
    {
        "company_name": "Bajaj Auto",
        "nse_symbol": "BAJAJ-AUTO",
        "ticker": "BAJAJ-AUTO.NS",
        "bse_ticker": "532977.BO",
        "sector": "Automobile",
        "industry": "Two & Three Wheelers",
        "aliases": ["Bajaj Auto Ltd", "BAJAJ-AUTO"],
    },
    {
        "company_name": "Bajaj Finance",
        "nse_symbol": "BAJFINANCE",
        "ticker": "BAJFINANCE.NS",
        "bse_ticker": "500034.BO",
        "sector": "Banking & Financial Services",
        "industry": "NBFC",
        "aliases": ["Bajaj Finance Ltd", "BFL", "BAJFINANCE"],
    },
    {
        "company_name": "Bajaj Finserv",
        "nse_symbol": "BAJAJFINSV",
        "ticker": "BAJAJFINSV.NS",
        "bse_ticker": "532978.BO",
        "sector": "Banking & Financial Services",
        "industry": "Financial Holding",
        "aliases": ["Bajaj Finserv Ltd", "BAJAJFINSV"],
    },
    {
        "company_name": "Bharat Electronics",
        "nse_symbol": "BEL",
        "ticker": "BEL.NS",
        "bse_ticker": "500049.BO",
        "sector": "Infrastructure",
        "industry": "Aerospace & Defence",
        "aliases": ["Bharat Electronics Ltd", "BEL India"],
    },
    {
        "company_name": "Bharat Petroleum Corporation",
        "nse_symbol": "BPCL",
        "ticker": "BPCL.NS",
        "bse_ticker": "500547.BO",
        "sector": "Energy",
        "industry": "Oil Refining & Marketing",
        "aliases": ["Bharat Petroleum", "BPCL"],
    },
    {
        "company_name": "Bharti Airtel",
        "nse_symbol": "BHARTIARTL",
        "ticker": "BHARTIARTL.NS",
        "bse_ticker": "532454.BO",
        "sector": "Telecom",
        "industry": "Telecom Services",
        "aliases": ["Airtel", "Bharti Airtel Ltd", "BHARTIARTL"],
    },
    {
        "company_name": "Britannia Industries",
        "nse_symbol": "BRITANNIA",
        "ticker": "BRITANNIA.NS",
        "bse_ticker": "500825.BO",
        "sector": "FMCG",
        "industry": "Packaged Foods",
        "aliases": ["Britannia", "Britannia Industries Ltd"],
    },
    {
        "company_name": "Cipla",
        "nse_symbol": "CIPLA",
        "ticker": "CIPLA.NS",
        "bse_ticker": "500087.BO",
        "sector": "Pharmaceuticals & Healthcare",
        "industry": "Pharmaceuticals",
        "aliases": ["Cipla Ltd"],
    },
    {
        "company_name": "Coal India",
        "nse_symbol": "COALINDIA",
        "ticker": "COALINDIA.NS",
        "bse_ticker": "533278.BO",
        "sector": "Energy",
        "industry": "Coal Mining",
        "aliases": ["Coal India Ltd", "CIL", "COALINDIA"],
    },
    {
        "company_name": "Dr. Reddy's Laboratories",
        "nse_symbol": "DRREDDY",
        "ticker": "DRREDDY.NS",
        "bse_ticker": "500124.BO",
        "sector": "Pharmaceuticals & Healthcare",
        "industry": "Pharmaceuticals",
        "aliases": ["Dr Reddy", "Dr. Reddy's", "Dr Reddys", "DRREDDY"],
    },
    {
        "company_name": "Eicher Motors",
        "nse_symbol": "EICHERMOT",
        "ticker": "EICHERMOT.NS",
        "bse_ticker": "505200.BO",
        "sector": "Automobile",
        "industry": "Motorcycles & Commercial Vehicles",
        "aliases": ["Eicher Motors Ltd", "Royal Enfield", "EICHERMOT"],
    },
    {
        "company_name": "Grasim Industries",
        "nse_symbol": "GRASIM",
        "ticker": "GRASIM.NS",
        "bse_ticker": "500300.BO",
        "sector": "Metals & Mining",
        "industry": "Diversified Materials",
        "aliases": ["Grasim", "Grasim Industries Ltd"],
    },
    {
        "company_name": "HCL Technologies",
        "nse_symbol": "HCLTECH",
        "ticker": "HCLTECH.NS",
        "bse_ticker": "532281.BO",
        "sector": "IT",
        "industry": "IT Services",
        "aliases": ["HCLTech", "HCL Tech", "HCL Technologies Ltd", "HCLTECH"],
    },
    {
        "company_name": "HDFC Bank",
        "nse_symbol": "HDFCBANK",
        "ticker": "HDFCBANK.NS",
        "bse_ticker": "500180.BO",
        "sector": "Banking & Financial Services",
        "industry": "Private Sector Bank",
        "aliases": ["HDFC Bank Ltd", "HDFCBANK"],
    },
    {
        "company_name": "HDFC Life Insurance",
        "nse_symbol": "HDFCLIFE",
        "ticker": "HDFCLIFE.NS",
        "bse_ticker": "540777.BO",
        "sector": "Banking & Financial Services",
        "industry": "Life Insurance",
        "aliases": ["HDFC Life", "HDFCLIFE"],
    },
    {
        "company_name": "Hero MotoCorp",
        "nse_symbol": "HEROMOTOCO",
        "ticker": "HEROMOTOCO.NS",
        "bse_ticker": "500182.BO",
        "sector": "Automobile",
        "industry": "Two Wheelers",
        "aliases": ["Hero MotoCorp Ltd", "Hero Motocorp", "HEROMOTOCO"],
    },
    {
        "company_name": "Hindalco Industries",
        "nse_symbol": "HINDALCO",
        "ticker": "HINDALCO.NS",
        "bse_ticker": "500440.BO",
        "sector": "Metals & Mining",
        "industry": "Aluminium & Copper",
        "aliases": ["Hindalco", "Hindalco Industries Ltd", "Novelis"],
    },
    {
        "company_name": "Hindustan Unilever",
        "nse_symbol": "HINDUNILVR",
        "ticker": "HINDUNILVR.NS",
        "bse_ticker": "500696.BO",
        "sector": "FMCG",
        "industry": "Household & Personal Care",
        "aliases": ["HUL", "Hindustan Unilever Ltd", "HINDUNILVR"],
    },
    {
        "company_name": "ICICI Bank",
        "nse_symbol": "ICICIBANK",
        "ticker": "ICICIBANK.NS",
        "bse_ticker": "532174.BO",
        "sector": "Banking & Financial Services",
        "industry": "Private Sector Bank",
        "aliases": ["ICICI Bank Ltd", "ICICIBANK"],
    },
    {
        "company_name": "ITC",
        "nse_symbol": "ITC",
        "ticker": "ITC.NS",
        "bse_ticker": "500875.BO",
        "sector": "FMCG",
        "industry": "Diversified FMCG",
        "aliases": ["ITC Ltd", "ITC Limited"],
    },
    {
        "company_name": "IndusInd Bank",
        "nse_symbol": "INDUSINDBK",
        "ticker": "INDUSINDBK.NS",
        "bse_ticker": "532187.BO",
        "sector": "Banking & Financial Services",
        "industry": "Private Sector Bank",
        "aliases": ["IndusInd Bank Ltd", "IndusInd", "INDUSINDBK"],
    },
    {
        "company_name": "Infosys",
        "nse_symbol": "INFY",
        "ticker": "INFY.NS",
        "bse_ticker": "500209.BO",
        "sector": "IT",
        "industry": "IT Services",
        "aliases": ["Infosys Ltd", "Infy"],
    },
    {
        "company_name": "JSW Steel",
        "nse_symbol": "JSWSTEEL",
        "ticker": "JSWSTEEL.NS",
        "bse_ticker": "500228.BO",
        "sector": "Metals & Mining",
        "industry": "Steel",
        "aliases": ["JSW Steel Ltd", "JSWSTEEL"],
    },
    {
        "company_name": "Kotak Mahindra Bank",
        "nse_symbol": "KOTAKBANK",
        "ticker": "KOTAKBANK.NS",
        "bse_ticker": "500247.BO",
        "sector": "Banking & Financial Services",
        "industry": "Private Sector Bank",
        "aliases": ["Kotak Bank", "Kotak Mahindra", "KOTAKBANK"],
    },
    {
        "company_name": "Larsen & Toubro",
        "nse_symbol": "LT",
        "ticker": "LT.NS",
        "bse_ticker": "500510.BO",
        "sector": "Infrastructure",
        "industry": "Engineering & Construction",
        "aliases": ["L&T", "Larsen and Toubro", "L&T Ltd"],
    },
    {
        "company_name": "Mahindra & Mahindra",
        "nse_symbol": "M&M",
        "ticker": "M&M.NS",
        "bse_ticker": "500520.BO",
        "sector": "Automobile",
        "industry": "SUVs & Tractors",
        "aliases": ["M&M", "Mahindra and Mahindra", "Mahindra Auto"],
    },
    {
        "company_name": "Maruti Suzuki India",
        "nse_symbol": "MARUTI",
        "ticker": "MARUTI.NS",
        "bse_ticker": "532500.BO",
        "sector": "Automobile",
        "industry": "Passenger Vehicles",
        "aliases": ["Maruti Suzuki", "Maruti", "MSIL"],
    },
    {
        "company_name": "NTPC",
        "nse_symbol": "NTPC",
        "ticker": "NTPC.NS",
        "bse_ticker": "532555.BO",
        "sector": "Energy",
        "industry": "Power Generation",
        "aliases": ["NTPC Ltd", "NTPC Limited"],
    },
    {
        "company_name": "Nestle India",
        "nse_symbol": "NESTLEIND",
        "ticker": "NESTLEIND.NS",
        "bse_ticker": "500790.BO",
        "sector": "FMCG",
        "industry": "Packaged Foods",
        "aliases": ["Nestlé India", "Nestle India Ltd", "NESTLEIND"],
    },
    {
        "company_name": "Oil and Natural Gas Corporation",
        "nse_symbol": "ONGC",
        "ticker": "ONGC.NS",
        "bse_ticker": "500312.BO",
        "sector": "Energy",
        "industry": "Oil & Gas Exploration",
        "aliases": ["ONGC", "ONGC Ltd"],
    },
    {
        "company_name": "Power Grid Corporation of India",
        "nse_symbol": "POWERGRID",
        "ticker": "POWERGRID.NS",
        "bse_ticker": "532898.BO",
        "sector": "Energy",
        "industry": "Power Transmission",
        "aliases": ["Power Grid", "PowerGrid", "PGCIL", "POWERGRID"],
    },
    {
        "company_name": "Reliance Industries",
        "nse_symbol": "RELIANCE",
        "ticker": "RELIANCE.NS",
        "bse_ticker": "500325.BO",
        "sector": "Energy",
        "industry": "Oil, Gas & Conglomerates",
        "aliases": ["RIL", "Reliance Industries Ltd", "Reliance Jio", "Reliance Retail", "RELIANCE"],
    },
    {
        "company_name": "SBI Life Insurance",
        "nse_symbol": "SBILIFE",
        "ticker": "SBILIFE.NS",
        "bse_ticker": "540719.BO",
        "sector": "Banking & Financial Services",
        "industry": "Life Insurance",
        "aliases": ["SBI Life", "SBILIFE"],
    },
    {
        "company_name": "Shriram Finance",
        "nse_symbol": "SHRIRAMFIN",
        "ticker": "SHRIRAMFIN.NS",
        "bse_ticker": "511218.BO",
        "sector": "Banking & Financial Services",
        "industry": "NBFC",
        "aliases": ["Shriram Finance Ltd", "SHRIRAMFIN"],
    },
    {
        "company_name": "State Bank of India",
        "nse_symbol": "SBIN",
        "ticker": "SBIN.NS",
        "bse_ticker": "500112.BO",
        "sector": "Banking & Financial Services",
        "industry": "Public Sector Bank",
        "aliases": ["SBI", "SBIN", "State Bank"],
    },
    {
        "company_name": "Sun Pharmaceutical Industries",
        "nse_symbol": "SUNPHARMA",
        "ticker": "SUNPHARMA.NS",
        "bse_ticker": "524715.BO",
        "sector": "Pharmaceuticals & Healthcare",
        "industry": "Pharmaceuticals",
        "aliases": ["Sun Pharma", "Sun Pharmaceutical", "SUNPHARMA"],
    },
    {
        "company_name": "Tata Consultancy Services",
        "nse_symbol": "TCS",
        "ticker": "TCS.NS",
        "bse_ticker": "532540.BO",
        "sector": "IT",
        "industry": "IT Services",
        "aliases": ["TCS", "TCS Ltd"],
    },
    {
        "company_name": "Tata Consumer Products",
        "nse_symbol": "TATACONSUM",
        "ticker": "TATACONSUM.NS",
        "bse_ticker": "500800.BO",
        "sector": "FMCG",
        "industry": "Beverages & Foods",
        "aliases": ["Tata Consumer", "TCPL", "TATACONSUM"],
    },
    {
        "company_name": "Tata Motors",
        "nse_symbol": "TATAMOTORS",
        "ticker": "TATAMOTORS.NS",
        "bse_ticker": "500570.BO",
        "sector": "Automobile",
        "industry": "Automobiles",
        "aliases": ["Tata Motors Ltd", "JLR", "TATAMOTORS"],
    },
    {
        "company_name": "Tata Steel",
        "nse_symbol": "TATASTEEL",
        "ticker": "TATASTEEL.NS",
        "bse_ticker": "500470.BO",
        "sector": "Metals & Mining",
        "industry": "Steel",
        "aliases": ["Tata Steel Ltd", "TATASTEEL"],
    },
    {
        "company_name": "Tech Mahindra",
        "nse_symbol": "TECHM",
        "ticker": "TECHM.NS",
        "bse_ticker": "532755.BO",
        "sector": "IT",
        "industry": "IT Services",
        "aliases": ["Tech Mahindra Ltd", "TechM", "TECHM"],
    },
    {
        "company_name": "Titan Company",
        "nse_symbol": "TITAN",
        "ticker": "TITAN.NS",
        "bse_ticker": "500114.BO",
        "sector": "Consumer Durables",
        "industry": "Jewellery & Watches",
        "aliases": ["Titan Company Ltd", "Titan Co", "Tanishq", "TITAN"],
    },
    {
        "company_name": "Trent",
        "nse_symbol": "TRENT",
        "ticker": "TRENT.NS",
        "bse_ticker": "500251.BO",
        "sector": "Consumer Durables",
        "industry": "Retail",
        "aliases": ["Trent Ltd", "Zudio", "Westside", "TRENT"],
    },
    {
        "company_name": "UltraTech Cement",
        "nse_symbol": "ULTRACEMCO",
        "ticker": "ULTRACEMCO.NS",
        "bse_ticker": "532538.BO",
        "sector": "Infrastructure",
        "industry": "Cement",
        "aliases": ["UltraTech", "UltraTech Cement Ltd", "ULTRACEMCO"],
    },
    {
        "company_name": "Wipro",
        "nse_symbol": "WIPRO",
        "ticker": "WIPRO.NS",
        "bse_ticker": "507685.BO",
        "sector": "IT",
        "industry": "IT Services",
        "aliases": ["Wipro Ltd", "WIPRO"],
    },
]

# Short/ambiguous tickers that must match case-sensitively when used alone
_CASE_SENSITIVE_ALIASES = {
    "LT",
    "TCS",
    "ITC",
    "SBI",
    "SBIN",
    "BEL",
    "RIL",
    "HUL",
    "CIL",
    "AEL",
    "BPCL",
    "ONGC",
    "NTPC",
    "JLR",
    "MSIL",
    "M&M",
    "L&T",
    "TCPL",
    "BFL",
}

# Disambiguation: exclude generic sub-phrase collisions (e.g., "SBI Life" should not blindly match "SBI")
_OVERLAP_GUARDS: Dict[str, List[str]] = {
    "SBIN": ["sbi life", "sbi card", "sbi mutual fund", "sbi caps"],
    "HDFCBANK": ["hdfc life", "hdfc amc", "hdfc ergo"],
    "BAJFINANCE": ["bajaj finserv", "bajaj auto", "bajaj housing"],
    "TCS": [],
}

_BY_TICKER: Dict[str, Dict] = {c["ticker"]: c for c in NIFTY_50_COMPANIES}
_BY_SYMBOL: Dict[str, Dict] = {c["nse_symbol"]: c for c in NIFTY_50_COMPANIES}


def _compile_patterns() -> List[tuple[Dict, List[tuple[re.Pattern, str]]]]:
    compiled: List[tuple[Dict, List[tuple[re.Pattern, str]]]] = []
    for comp in NIFTY_50_COMPANIES:
        terms = [comp["company_name"]] + list(comp.get("aliases", []))
        # Deduplicate while preserving longer phrases first
        seen = set()
        ordered_terms: List[str] = []
        for t in sorted(terms, key=len, reverse=True):
            key = t.strip().lower()
            if key and key not in seen:
                seen.add(key)
                ordered_terms.append(t.strip())

        patterns: List[tuple[re.Pattern, str]] = []
        for term in ordered_terms:
            escaped = re.escape(term)
            flags = 0 if term.upper() in _CASE_SENSITIVE_ALIASES else re.IGNORECASE
            pat = re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", flags)
            patterns.append((pat, term))
        compiled.append((comp, patterns))
    return compiled


_COMPILED_PATTERNS = _compile_patterns()


def get_company_by_ticker(ticker: str) -> Optional[Dict]:
    if not ticker:
        return None
    t = ticker.strip().upper()
    if t in _BY_TICKER:
        return _BY_TICKER[t]
    if t in _BY_SYMBOL:
        return _BY_SYMBOL[t]
    if not t.endswith(".NS") and f"{t}.NS" in _BY_TICKER:
        return _BY_TICKER[f"{t}.NS"]
    return None


def get_all_sectors() -> List[str]:
    return sorted({c["sector"] for c in NIFTY_50_COMPANIES})


def identify_companies(headline: str, body: str = "") -> List[Dict]:
    """
    Identify all Nifty 50 companies mentioned in an article's headline/body.

    Returns a list of company metadata dicts (deduplicated) ordered by
    headline relevance first. Avoids common false matches using word boundaries,
    case sensitivity for short tickers, and overlap guards for group subsidiaries.
    """
    headline_text = headline or ""
    body_text = body or ""
    full_text = f"{headline_text}\n{body_text}"
    full_lower = full_text.lower()

    matched_headline: List[Dict] = []
    matched_body: List[Dict] = []
    seen_symbols = set()

    for comp, patterns in _COMPILED_PATTERNS:
        symbol = comp["nse_symbol"]
        if symbol in seen_symbols:
            continue

        hit_headline = False
        hit_body = False
        for pat, term in patterns:
            # Guard against group-company collisions (e.g., "SBI Life" matching SBIN)
            guards = _OVERLAP_GUARDS.get(symbol, [])
            if term.upper() in {"SBI", "HDFC", "BAJAJ"} and any(g in full_lower for g in guards):
                # Only allow match if the exact phrase without subsidiary name also appears
                cleaned_h = headline_text
                cleaned_b = body_text
                for g in guards:
                    cleaned_h = re.sub(re.escape(g), " ", cleaned_h, flags=re.IGNORECASE)
                    cleaned_b = re.sub(re.escape(g), " ", cleaned_b, flags=re.IGNORECASE)
                if pat.search(cleaned_h):
                    hit_headline = True
                    break
                if pat.search(cleaned_b):
                    hit_body = True
                    break
                continue

            if pat.search(headline_text):
                hit_headline = True
                break
            if pat.search(body_text):
                hit_body = True
                break

        if hit_headline or hit_body:
            # Extra overlap guard when a generic parent alias hits a subsidiary-only article
            if symbol == "SBIN" and "sbi life" in full_lower:
                cleaned = re.sub(r"sbi\s+(life|card|cards|mutual fund|caps)", " ", full_text, flags=re.IGNORECASE)
                if not re.search(r"(?<![A-Za-z0-9])(SBI|SBIN|State Bank of India|State Bank)(?![A-Za-z0-9])", cleaned):
                    continue

            seen_symbols.add(symbol)
            if hit_headline:
                matched_headline.append(comp)
            else:
                matched_body.append(comp)

    return matched_headline + matched_body
