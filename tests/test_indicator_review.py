"""Deterministic financial regressions. The 15x P/E below is a controlled input."""

import json
from datetime import datetime
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pandas as pd

from models import growth_model
from models.safety_model import assess_company_safety, assess_etf_structure
from stock import dividend
from stock.peers import _positive_pe
from valuation.analyzer import ValuationAnalyzer, _calc_ttm_eps, _get_ttm_for_date


def quarters():
    values = (0.68, 0.62, 0.71, 1.20, 0.80, 1.29, 3.39, 1.32)
    return [
        {"year": 2024 + i // 4, "quarter": i % 4 + 1, "eps": eps}
        for i, eps in enumerate(values, start=3)
    ]


def sample(count=60, **info):
    # At these dates the latest public TTM in the fixture is 6.68.
    frame = pd.DataFrame(
        {"close": [100.2] * count},
        index=pd.bdate_range("2026-08-17", periods=count, tz="Asia/Taipei"),
    )
    return ValuationAnalyzer(
        "2303",
        quarters(),
        {"1y": {"df": frame}},
        [],
        {},
        {"currentPrice": 102, "price_date": "2026-12-14", **info},
    )


def test_trailing_earnings_do_not_receive_a_second_growth_premium():
    result = sample().full_analysis()
    fp = result["fair_price_range"]
    assert fp["ttm_eps"] == 6.8 and fp["pe_p50"] == 15
    assert fp["fair"] == fp["cheap"] == fp["expensive"] == 102
    assert fp["two_year_eps"] == 5.005 and fp["two_year_price"] == 75.08
    assert fp["largest_quarter_pct"] == 49.85
    assert result["peg"]["eps_growth_pct"] == 111.84
    assert result["peg"]["pe"] == fp["current_pe"] == 15
    assert result["margin_of_safety"]["margin_of_safety_pct"] == 0
    assert "safe_buy_price" not in result["margin_of_safety"]
    assert result["overall_rating"] is None
    valuation = result["health_score"]["components"]["valuation"]
    assert valuation["basis"] == "two_year_eps"
    assert valuation["eps_used"] == 5.005 and valuation["pe_used"] == 20.38
    assert valuation["score"] == 41.0


def test_short_history_keeps_eps_and_current_pe_only():
    data = sample(59).full_analysis()
    assert data["valuation_status"] == "short_history"
    assert data["fair_price_range"]["fair"] is None
    assert data["fair_price_range"]["current_pe"] == 15
    assert data["margin_of_safety"] is None
    component = data["health_score"]["components"]["valuation"]
    assert component["score"] is None and component["reason"] == "short_history"
    assert "59" in component["note"] and "60" in component["note_en"]
    assert (
        sample(60).calculate_health_score()["components"]["valuation"]["score"]
        is not None
    )


def test_yahoo_fallback_does_not_revive_conflicting_or_stale_eps():
    for args, reason in [
        ({"trailingEps": 0}, "conflict"),
        ({"price_date": "2027-04-01", "trailingEps": 9}, "stale"),
    ]:
        data = sample(**args).full_analysis()
        assert data["valuation_status"] == reason
        component = data["health_score"]["components"]["valuation"]
        assert component["reason"] == reason and component["score"] is None
        assert data["fair_price_range"] is None and data["peg"]["peg"] is None
        assert data["quality_score"]["graham_number"] is None


def test_missing_quarter_cannot_carry_forward_a_positive_multiple():
    ttm, records = _calc_ttm_eps(quarters()[:-1])
    assert _get_ttm_for_date(datetime(2026, 11, 13), ttm, records) == 6.68
    assert _get_ttm_for_date(datetime(2026, 11, 14), ttm, records) is None
    assert _calc_ttm_eps(quarters() + [dict(quarters()[0], eps=7)]) == ({}, [])


def statements():
    dates = pd.to_datetime(["2022-12-31", "2023-12-31", "2024-12-31"])
    bs = pd.DataFrame(
        {
            "Total Assets": [90, 100, 120],
            "Long Term Debt": [30, 22, 15],
            "Current Assets": [35, 40, 60],
            "Current Liabilities": [25, 30, 30],
            "Retained Earnings": [5, 7, 10],
            "Total Liabilities": [60, 60, 60],
        },
        index=dates,
    ).T
    income = pd.DataFrame(
        {
            "Total Revenue": [80, 120],
            "Gross Profit": [20, 42],
            "Net Income": [5, 10],
            "EBIT": [8, 15],
        },
        index=dates[1:],
    ).T
    cash = pd.DataFrame(
        {
            "Operating Cash Flow": [6, 12],
            "Issuance Of Capital Stock": [3, 0],
        },
        index=dates[1:],
    ).T
    return bs, income, cash


def quality(bs, income, cash, industry=""):
    return ValuationAnalyzer(
        "TEST",
        [],
        {},
        [],
        {"industry": industry},
        {"marketCap": 150, "totalRevenue": 99, "totalAssets": 88},
        balance_sheet=bs,
        financials=income,
        cashflow=cash,
    ).full_analysis()["quality_score"]


def test_annual_inputs_use_three_balance_dates_and_matched_cashflows():
    bs, income, cash = statements()
    q = quality(bs, income, cash)
    assert q["annual_period"] == "2024-12-31"
    assert q["piotroski_f_score"] == 9 and q["cash_conversion"] == 1.2
    z = assess_company_safety(
        {"asset_type": "stock"}, {"marketCap": 150}, balance_sheet=bs, financials=income
    )
    assert q["altman_z_score"] == z["score"]
    assert quality(bs, income, cash, "金融保險業")["piotroski_f_score"] is None


def test_a_missing_issuance_line_is_not_zero_issuance():
    bs, income, cash = statements()
    partial = quality(bs, income, cash.iloc[:1])
    assert partial["piotroski_f_score"] is None
    details = partial["piotroski_details"]
    assert details["available_count"] == 8
    assert [s["name"] for s in details["signals"] if not s["available"]] == [
        "no_new_shares"
    ]
    cash.iloc[1, -1] = 1
    assert quality(bs, income, cash)["piotroski_f_score"] == 8


def test_cross_period_annual_inputs_are_rejected():
    bs, income, cash = statements()
    assert quality(bs, income.iloc[:, :1], cash)["altman_z_score"] is None
    assert quality(bs, income, cash.iloc[:, :1])["cash_conversion"] is None
    assert quality(bs.iloc[:, 1:], income, cash)["piotroski_f_score"] is None


def test_cash_flow_does_not_use_ytd_income_as_annual_income():
    info = {
        "netIncomeToCommon": 10,
        "operatingCashflow": 40,
        "_field_provenance": {"netIncomeToCommon": {"observed_at": "2026-Q3"}},
    }
    assert sample(**info)._cash_conversion() is None
    assert sample(returnOnAssets=float("nan"))._score_profitability() == 50


def monthly():
    return [
        {"year": 2024 + i // 12, "month": i % 12 + 1, "revenue": 10000 + i}
        for i in range(24)
    ]


def test_growth_rejects_undefined_features_and_keeps_validation_gate():
    records = monthly()
    growth = growth_model.assess_revenue_growth(records, {})
    assert growth["rating"] is None and growth["status"] == "reference_estimate"
    assert "secondary_eps_target" not in growth and "confidence" not in growth
    assert 0 <= growth["positive_growth_probability"] <= 1
    records[0]["revenue"] = 0
    assert growth_model.assess_revenue_growth(records, {})["status"] == "zero_base"
    assert growth_model.assess_revenue_growth(records[1:], {})["prediction"] is None


def test_wrong_artifact_or_feature_order_prevents_scoring(monkeypatch):
    data = json.loads(growth_model.ARTIFACT_PATH.read_text(encoding="utf-8"))
    source = Mock()
    monkeypatch.setattr(growth_model, "ARTIFACT_PATH", source)
    for invalid in [
        "bad",
        "{}",
        json.dumps({**data, "features": data["features"][::-1]}),
    ]:
        source.read_text.return_value = invalid
        assert (
            growth_model.assess_revenue_growth(monthly(), {})["status"]
            == "model_incompatible"
        )


def test_etf_expense_uses_decimal_and_zero_cost_is_valid():
    base = {"total_assets": 1e9, "avg_volume": 1e6}
    for ratio, expected in [(0.004, 60), (0, 100)]:
        result = assess_etf_structure({**base, "expense_ratio": ratio})
        assert result["components"]["cost"]["score"] == expected
        assert "confidence" not in result


def test_missing_dividend_year_never_reuses_older_payments(monkeypatch):
    year = datetime.now(ZoneInfo("Asia/Taipei")).year
    dates = [f"{y}-{m}-10" for y in range(year - 3, year) for m in ("01", "12")]
    frame = pd.DataFrame(
        {
            "Close": [100, 100, 50, 50, 75, 75],
            "Dividends": [0, 2, 0, 2, 0, 3],
        },
        index=pd.to_datetime(dates),
    )
    snapshot = Mock()
    snapshot.history.return_value = frame
    snapshot.info.return_value = {"currentPrice": 60}
    monkeypatch.setattr(dividend, "cache_get", lambda *a, **kw: None)
    monkeypatch.setattr(dividend, "cache_set", lambda *a, **kw: None)
    result = dividend.get_dividend_data("TEST", snapshot=snapshot)
    assert result["source"] == "Yahoo Finance history"
    assert result["observed_at"] == dates[-1]
    assert datetime.fromisoformat(result["fetched_at"]).tzinfo is not None
    assert result["avg_yield_3y"] == 3.33
    assert result["latest_yield"] == 5
    frame.iloc[-1, 1] = 0
    result = dividend.get_dividend_data("TEST", snapshot=snapshot)
    assert result["last_completed_year"] is None
    assert result["avg_yield_3y"] is None and result["latest_yield"] is None


def test_peer_pe_rejects_nonpositive_and_nonfinite_values():
    for value in (float("inf"), float("nan"), 0, -8, None):
        assert _positive_pe(value) is None
    assert _positive_pe(12.34) == 12.34
