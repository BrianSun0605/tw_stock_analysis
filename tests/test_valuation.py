from datetime import datetime

import pandas as pd

from valuation.analyzer import ValuationAnalyzer, _calc_ttm_eps, _get_ttm_for_date


def _eps(year, quarter, value=1.0):
    return {
        "year": year,
        "quarter": quarter,
        "eps": value,
        "label": f"Q{quarter} {year}",
    }


def _analyzer(eps_data=None, stock_info=None, price_info=None):
    prices = pd.DataFrame(
        {"close": [100.0] * 12},
        index=pd.date_range("2025-01-01", periods=12, freq="D"),
    )
    return ValuationAnalyzer(
        "2330",
        eps_data or [],
        {"1y": {"df": prices}},
        [],
        stock_info or {"name": "測試公司"},
        price_info or {"currentPrice": 100.0},
    )


def test_ttm_eps_requires_four_consecutive_quarters():
    data = [_eps(2024, 1), _eps(2024, 2), _eps(2024, 4), _eps(2025, 1)]
    ttm_map, _ = _calc_ttm_eps(data)
    assert ttm_map == {}


def test_historical_pe_uses_only_financials_available_on_that_date():
    data = [_eps(2024, 1), _eps(2024, 2), _eps(2024, 3), _eps(2024, 4), _eps(2025, 1)]
    ttm_map, eps_sorted = _calc_ttm_eps(data)
    assert _get_ttm_for_date(datetime(2025, 5, 14), ttm_map, eps_sorted) == 4.0
    assert _get_ttm_for_date(datetime(2025, 5, 15), ttm_map, eps_sorted) == 4.0


def test_eps_growth_requires_two_complete_ttm_windows():
    analyzer = _analyzer([_eps(2024, q, q) for q in range(1, 5)])
    assert analyzer._calc_eps_growth_rate() is None


def test_eps_growth_rejects_quarter_gaps():
    data = [_eps(2023, q) for q in range(1, 5)] + [
        _eps(2024, 1),
        _eps(2024, 2),
        _eps(2024, 4),
        _eps(2025, 1),
    ]
    analyzer = _analyzer(data)
    assert analyzer._calc_eps_growth_rate() is None


def test_financial_industry_is_excluded_from_altman_in_chinese():
    analyzer = _analyzer(stock_info={"name": "測試金控", "industry": "金融保險業"})
    assert analyzer._is_financial is True
    assert analyzer._calc_altman_z_score() is None


def test_etf_score_is_unavailable_when_data_coverage_is_too_low():
    analyzer = _analyzer(stock_info={"name": "測試 ETF", "is_etf": True})
    score = analyzer._calculate_etf_health_score()
    assert score["total_score"] is None
    assert score["coverage"] == 0


def test_piotroski_does_not_award_missing_history():
    analyzer = _analyzer(
        price_info={"currentPrice": 100, "returnOnAssets": 0.12, "totalCash": 10}
    )
    details = analyzer._calc_piotroski_details()
    assert details["score"] is None
    assert details["available_count"] < 9


def test_overall_rating_does_not_fill_missing_models_with_neutral_scores():
    analyzer = _analyzer(
        price_info={
            "currentPrice": 100,
            "earningsGrowth": 0.1,
            "returnOnEquity": 0.15,
            "profitMargins": 0.1,
            "returnOnAssets": 0.08,
            "freeCashflow": 1_000_000,
            "operatingCashflow": 1_000_000,
            "netIncomeToCommon": 800_000,
        }
    )
    analyzer.price_data["3m"] = {"df": analyzer.price_data["1y"]["df"]}
    assert "total_score" not in analyzer.calculate_health_score()
    rating = analyzer.calculate_overall_rating()
    assert rating["score"] is None
    assert rating["rating"] == "N/A"
    assert rating["coverage"] < 0.5


def test_health_score_is_unavailable_when_cash_balance_is_not_cash_flow():
    analyzer = _analyzer(
        price_info={
            "currentPrice": 100,
            "earningsGrowth": 0,
            "returnOnEquity": 0,
            "totalCash": 10,
        }
    )
    health = analyzer.calculate_health_score()
    assert health["coverage"] == 0.48
    analyzer.price_info["operatingCashflow"] = 0
    assert analyzer.calculate_health_score()["coverage"] == 0.53
    assert "total_score" not in health and "level" not in health


def test_analysis_text_reports_coverage_without_a_total():
    text = _analyzer().generate_analysis_text()
    assert "七維度資料覆蓋率" in text
    assert "健康評分" not in text


def test_full_analysis_exposes_altman_status():
    quality = _analyzer().full_analysis()["quality_score"]
    assert quality["altman_status"] == "unavailable"


def test_etf_analysis_text_never_formats_none_as_score():
    analyzer = _analyzer(stock_info={"name": "測試 ETF", "is_etf": True})
    text = analyzer._generate_etf_analysis_text()
    assert "None 分" not in text
    assert "資料不足" in text


def test_annual_z_excludes_official_partial_year_revenue():
    fields = {
        "totalAssets": 100,
        "currentAssets": 60,
        "currentLiabilities": 40,
        "totalLiabilities": 60,
        "retainedEarnings": 10,
        "marketCap": 120,
        "ebit": 5,
        "totalRevenue": 80,
        "_field_provenance": {
            "totalRevenue": {"observed_at": "2026-Q3"},
            "ebit": {"observed_at": "2025-12-31"},
        },
    }
    assert _analyzer(price_info=fields)._calc_altman_z_score() is None


def test_zero_trailing_eps_is_not_replaced_with_an_old_positive_window():
    quarters = [_eps(2024, quarter) for quarter in range(1, 5)]
    analyzer = _analyzer(quarters, price_info={"currentPrice": 10, "trailingEps": 0})
    assert analyzer.get_fair_price_range() is None
    quarters.append(_eps(2025, 3))
    assert _analyzer(quarters).get_fair_price_range() is None


def _valuation_fixture(earnings, **info):
    # The latest available report on all 60 price dates is 2025 Q2.
    first_year = 2026 - len(earnings) // 4
    eps = [_eps(first_year + i // 4, i % 4 + 1, v) for i, v in enumerate(earnings)]
    prices = pd.DataFrame(
        {"close": 120.0}, index=pd.bdate_range("2025-08-15", periods=60)
    )
    return ValuationAnalyzer(
        "TEST",
        eps,
        {"1y": {"df": prices}, "3m": {"df": prices}},
        [],
        {},
        {"currentPrice": 120.0, "returnOnAssets": 0.03, **info},
    )


def test_sustained_growth_keeps_valuation_without_a_weighted_total():
    model = _valuation_fixture([1] * 4 + [2] * 4 + [4] * 4)
    report = model.full_analysis()
    fair = report["fair_price_range"]
    assert set(fair["earnings_check"]["flags"]) == {"wide_range", "deviation"}
    score = report["health_score"]
    component = score["components"]["valuation"]
    assert report["valuation_status"] == component["status"] == "available"
    assert component["basis"] == "trailing_eps" and component["eps_used"] == 16
    assert component["pe_used"] == 7.5 and component["pe_p50"] == 10
    assert component["score"] == 61.2
    assert score["coverage"] == 0.8 and "total_score" not in score
    # Changing the spot price affects only the valuation component in this fixture.
    doubled = _valuation_fixture([1] * 4 + [2] * 4 + [4] * 4, currentPrice=240)
    higher = doubled.calculate_health_score()
    assert higher["coverage"] == score["coverage"]
    assert higher["components"]["valuation"]["score"] == 37.5
    assert "level" not in higher and "total_score" not in higher


def test_older_high_eps_cannot_boost_a_declining_company():
    model = _valuation_fixture([3] * 4 + [2] * 4 + [1, 1, 1, 3])
    fair = model.get_fair_price_range()
    assert fair["earnings_check"]["median_eps"] == 8
    assert "concentrated" in fair["earnings_check"]["flags"]
    component = model.calculate_health_score()["components"]["valuation"]
    assert component["basis"] == "trailing_eps" and component["eps_used"] == 6
    assert component["pe_used"] == 20


def test_loss_year_needs_a_positive_comparable_earnings_baseline():
    recovered = _valuation_fixture([-1] * 4 + [1] * 4 + [2] * 4)
    component = recovered.calculate_health_score()["components"]["valuation"]
    assert component["basis"] == "median_eps" and component["eps_used"] == 4
    losses = _valuation_fixture([-1] * 8 + [2] * 4)
    report = losses.full_analysis()
    assert report["valuation_status"] == "available"
    component = report["health_score"]["components"]["valuation"]
    assert component["score"] is None and component["reason"] == "no_positive_baseline"
    assert "跨年" in component["note"]


def test_recent_eps_with_no_valid_market_price_is_distinct_from_short_history():
    quarters = [_eps(2025, q) for q in (1, 2, 3, 4)]
    model = ValuationAnalyzer("TEST", quarters, {}, [], {}, {})
    result = model.full_analysis()
    component = result["health_score"]["components"]["valuation"]
    assert result["valuation_status"] == component["reason"] == "missing_price"
    assert component["score"] is None and "股價" in component["note"]


def test_unusable_valuation_never_adds_weight_or_a_neutral_score():
    for reason, model in (
        ("source_stale", _valuation_fixture([1] * 12, _price_stale=True)),
        ("nonpositive", _valuation_fixture([1] * 8 + [0] * 4)),
        ("missing", _valuation_fixture([])),
    ):
        report = model.full_analysis()
        component = report["health_score"]["components"]["valuation"]
        assert report["valuation_status"] == component["reason"] == reason
        assert component["status"] == "unavailable" and component["score"] is None
        assert component["note"] and component["note_en"]
        assert report["health_score"]["coverage"] < 0.7
