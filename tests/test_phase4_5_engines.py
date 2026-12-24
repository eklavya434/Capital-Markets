"""Phases 4 & 5 tests: Sector-specific fundamentals, exact coverage, INSUFFICIENT_DATA, full hash & LLM immutability."""

from __future__ import annotations

from unittest.mock import patch

from intelligence.fundamental_analysis import extract_fundamentals
from intelligence.investment_engine import (
    MODEL_VERSION,
    _build_data_hash,
    evaluate_investment_score,
)


def test_bank_sector_profile_and_no_neutral_imputation():
    empty = extract_fundamentals({}, sector="Banking & Financial Services")
    assert empty["fundamental_score"] is None
    assert empty["data_coverage_pct"] == 0.0
    assert empty["fundamental_outlook"] == "Insufficient Data"
    assert empty["gnpa_pct"] is None

    bank = extract_fundamentals(
        {"returnOnEquity": 0.16, "returnOnAssets": 0.018, "priceToBook": 2.4},
        sector="Banking & Financial Services",
    )
    assert bank["sector_profile"] == "Banking & Financial Services"
    # 3 of 8 Banking profile metrics present -> 37.5% (eps/dividend_yield NOT counted!)
    assert bank["scored_metrics_count"] == 3
    assert bank["profile_metrics_count"] == 8
    assert bank["data_coverage_pct"] == 37.5
    assert bank["fundamental_score"] is not None and bank["fundamental_score"] > 65


def test_coverage_excludes_unscored_metrics():
    # Supply ONLY eps and dividendYield — neither is in Default profile
    res = extract_fundamentals({"trailingEps": 45.0, "dividendYield": 0.02}, sector="Default")
    assert res["data_coverage_pct"] == 0.0
    assert res["fundamental_score"] is None


def test_insufficient_data_state_returned_when_no_evidence():
    res = evaluate_investment_score(
        company_name="Empty Co",
        nse_symbol="EMPTY",
        news_impact={"news_impact_score": 0.0, "article_count": 0},
        technical_data={},
        fundamental_data={"fundamental_score": None, "data_coverage_pct": 0.0},
        market_score=50.0,
        use_llm_explanation=False,
    )
    assert res["recommendation"] == "INSUFFICIENT_DATA"
    assert res["model_version"] == MODEL_VERSION
    assert res["confidence"] == 0.0


def test_data_hash_changes_when_fundamentals_or_technicals_change():
    h1 = _build_data_hash({"news_impact_score": 10, "article_count": 1}, None, {"technical_score": 50}, {"fundamental_score": 60, "data_coverage_pct": 50}, 50.0)
    h2 = _build_data_hash({"news_impact_score": 10, "article_count": 1}, None, {"technical_score": 70}, {"fundamental_score": 60, "data_coverage_pct": 50}, 50.0)
    h3 = _build_data_hash({"news_impact_score": 10, "article_count": 1}, None, {"technical_score": 50}, {"fundamental_score": 75, "data_coverage_pct": 50}, 50.0)
    assert h1 != h2
    assert h1 != h3


def test_llm_cannot_alter_deterministic_recommendation():
    with patch("intelligence.investment_engine.generate_llm_text", return_value="You should definitely STRONG BUY this stock!"):
        res = evaluate_investment_score(
            company_name="Risky Corp",
            nse_symbol="RISKY",
            news_impact={
                "news_impact_score": -80.0,
                "article_count": 2,
                "avg_credibility": 0.98,
                "material_negative_risk": True,
                "material_negative_reason": "Regulatory ban",
            },
            technical_data={"technical_score": 60.0, "sma_20": 100.0},
            fundamental_data={"fundamental_score": 65.0, "data_coverage_pct": 60.0, "debt_to_equity": 250.0},
            market_score=50.0,
            use_llm_explanation=True,
        )
    assert res["recommendation"] in ("REDUCE", "SELL")
    assert res["risk_constraints"]["governance_override"] is True
    assert res["risk_constraints"]["debt_risk"] is True
