"""Offline regressions for provider failure, financial diagnostics and estimation."""

import json
from datetime import date
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from models.growth_model import (
    ARTIFACT_PATH,
    assess_revenue_growth,
    validation_failures,
)
from models.safety_model import assess_company_safety, assess_etf_structure
from news.aggregator import NewsAggregator, classify_sentiment, sentiment_context
from news.base_provider import NewsItem
from research.backtest.train_growth_model import (
    build_samples,
    fit_ridge,
    fit_robust_ridge,
    time_splits,
)
from services.market_snapshot import MarketDataSnapshot
from stock import availability, data, etf_nav, finmind, official_financials
from stock.etf_nav import align_nav
from valuation.analyzer import ValuationAnalyzer, _calc_ttm_eps


def test_incomplete_validation_cannot_be_overridden_by_a_passed_flag():
    model = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
    model["deployment_gate"]["passed"] = True
    for check in model["deployment_gate"]["checks"].values():
        check["passed"] = True
    assert {
        "mae_vs_best_baseline",
        "point_in_time_archive",
        "non_overlapping_labels",
    } <= set(validation_failures(model))


def test_forecast_labels_mature_before_the_next_split():
    samples = pd.DataFrame({"observed_period": range(2019 * 12, 2026 * 12)})
    training, validation, test = time_splits(samples)
    assert training.observed_period.max() + 12 < validation.observed_period.min()
    assert validation.observed_period.max() + 12 < test.observed_period.min()
    assert len(test) == 12


def test_extreme_outcomes_are_not_filtered_using_future_growth():
    panel = pd.DataFrame(
        [
            {
                "year": 2018 + i // 12,
                "month": i % 12 + 1,
                "stock_id": "TEST",
                "market": "上市",
                "revenue_thousand": 15000 if i < 24 else 90000,
            }
            for i in range(36)
        ]
    )
    assert build_samples(panel).target_growth.tolist() == [5.0]


def test_robust_candidate_reduces_an_outliers_influence():
    x = np.linspace(-1, 1, 101).reshape(-1, 1)
    y = x[:, 0] * 0.5
    y[-1] = 30
    ordinary = fit_ridge(x, y, 0.1)[1][0]
    robust = fit_robust_ridge(x, y, 0.1)[1][0]
    assert abs(robust - 0.5) < abs(ordinary - 0.5)


def test_old_revenue_cannot_enter_forecast():
    records = [
        {
            "year": 2024 + i // 12,
            "month": i % 12 + 1,
            "revenue": 13000,
            "status": "official",
        }
        for i in range(24)
    ]
    records[5]["status"] = "stale"
    result = assess_revenue_growth(records, {})
    assert result["status"] == "stale_inputs" and result["prediction"] is None


def test_finmind_cooldown_honors_retry_after_without_waiting():
    response = Mock(status_code=429, headers={"Retry-After": "20"})
    with (
        patch.object(availability, "_UNTIL", {}),
        patch.object(availability.time, "monotonic", return_value=100) as now,
        patch.object(finmind.requests, "get", return_value=response) as get,
    ):
        for _ in range(2):
            try:
                finmind.get_daily_prices("2330")
            except finmind.FinMindSourceError:
                pass
            else:
                raise AssertionError("expected cooldown")
        assert get.call_count == 1
        now.return_value = 121
        assert not availability.cooling_down("finmind")


def test_yahoo_rate_limit_is_shared_and_separate_from_finmind():
    error = type("YFRateLimitError", (Exception,), {})
    fetch = Mock(side_effect=error())
    with patch.object(availability, "_UNTIL", {}):
        for _ in range(2):
            try:
                availability.yahoo_call(fetch)
            except TimeoutError:
                pass
        assert fetch.call_count == 1
        assert not availability.cooling_down("finmind")


def test_revision_and_stale_cache_do_not_reset_timestamp():
    row = {
        "observed_at": "2025-12-31",
        "fetched_at": "2026-01-01",
        "year": 2025,
        "quarter": 4,
        "eps": 2,
        "status": "fallback",
        "data_value": {"value": 2, "status": "fallback"},
    }
    with (
        patch.object(availability, "cache_get", return_value=[row]),
        patch.object(availability, "cache_set") as store,
    ):
        recovered = availability.reconcile("TEST", "eps", [])
        assert recovered[0]["status"] == recovered[0]["data_value"]["status"] == "stale"
        assert recovered[0]["fetched_at"] == row["fetched_at"]
        assert not store.called
        revised = availability.reconcile("TEST", "eps", [{**row, "eps": 3}])
        assert revised[0]["revision"] == {"previous": 2, "current": 3}
        assert store.call_count == 1


def test_daily_price_recovery_marks_the_original_observation():
    prior = {
        "rows": [
            {"date": date.today().isoformat(), "low": 10, "high": 12, "close": 11}
        ],
        "fetched_at": "original",
        "source": "Yahoo Finance",
    }
    info = {}
    with (
        patch.object(data, "_fetch_price_history", return_value=pd.DataFrame()),
        patch.object(data, "cache_get", return_value=prior),
        patch.object(data, "cache_set") as store,
    ):
        assert data._price_history(None, "TEST", info)["close"].iloc[-1] == 11
        assert info["_price_stale"] and info["_price_fetched_at"] == "original"
        assert not store.called
        prior["rows"][0]["date"] = "2000-01-01"
        assert data._price_history(None, "TEST", {}).empty


def test_qtr_provider_conflict_blocks_pricing():
    rows = [{"year": 2025, "quarter": q, "eps": 3} for q in range(1, 5)]
    with (
        patch.object(data, "cache_get", return_value=None),
        patch.object(data, "cache_set"),
        patch.object(data, "_fetch_eps_yfinance", return_value=rows),
        patch.object(
            data, "get_finmind_quarterly_eps", return_value=[dict(rows[-1], eps=6)]
        ),
        patch.object(data, "_plot_eps_chart", return_value=None),
    ):
        observations, _ = data.get_eps_data("TEST")
    model = ValuationAnalyzer("TEST", observations, {}, [], {}, {"currentPrice": 12})
    assert model.full_analysis()["valuation_status"] == "source_conflict"
    component = model.calculate_health_score()["components"]["valuation"]
    assert component["score"] is None and component["reason"] == "source_conflict"
    assert model.get_fair_price_range() is None


def test_concentrated_earnings_use_same_quarter_median_for_health_only():
    eps = [
        {"year": 2022 + i // 4, "quarter": i % 4 + 1, "eps": amount}
        for i, amount in enumerate([1] * 11 + [10])
    ]
    frame = pd.DataFrame(
        {"close": 60.0}, index=pd.bdate_range("2024-05-15", periods=60)
    )
    model = ValuationAnalyzer(
        "TEST", eps, {"1y": {"df": frame}}, [], {}, {"currentPrice": 60}
    )
    report = model.full_analysis()
    fp = report["fair_price_range"]
    check = fp["earnings_check"]
    assert check["median_eps"] == 4 and check["median_price"] == 60
    assert fp["ttm_eps"] == 13 and "concentrated" in check["flags"]
    component = report["health_score"]["components"]["valuation"]
    assert component["status"] == "available" and component["weight"] == "20%"
    assert component["basis"] == "median_eps" and component["eps_used"] == 4
    assert component["pe_used"] == 15 and component["score"] == 50
    assert fp["current_pe"] == 4.62 and fp["fair"] == 195
    assert "total_score" not in report["health_score"]
    assert "未列入健康度" not in report["analysis_text"]
    assert any(w["type"] == "獲利波動" for w in report["risk_warnings"])


def test_financial_screen_needs_consolidated_equity_and_matching_balance():
    fields = {
        "totalAssets": 10000000,
        "totalLiabilities": 9500000,
        "totalEquity": 500000,
        "consolidatedNetIncome": -50000,
        "comprehensiveIncome": 12000,
        "netLoans": 8000000,
        "deposits": 9000000,
    }
    snapshot = {
        "report_type": "basi",
        "status": "official",
        "observed_at": "2025-Q2",
        "fields": fields,
        "financial_peers": {"count": 6, "median_equity_ratio": 0.08},
    }
    screen = assess_company_safety({}, {}, financial_snapshot=snapshot)
    assert screen["components"]["equity_assets"]["value"] == 0.05
    assert screen["components"]["loans_deposits"]["value"] == 8 / 9
    assert screen["components"]["income_assets_ytd"]["value"] == -0.005
    assert screen["flags"] == ["below_median_equity", "net_loss"]
    assert screen["rating"] is None and screen["score"] is None
    for kind in ("ins", "fh", "bd"):
        result = assess_company_safety(
            {}, {}, financial_snapshot={**snapshot, "report_type": kind}
        )
        assert "loans_deposits" not in result["components"]
    fields["totalEquity"] = 700000
    assert not assess_company_safety({}, {}, financial_snapshot=snapshot)["components"]
    fields["stockholdersEquity"] = fields.pop("totalEquity")
    assert not assess_company_safety({}, {}, financial_snapshot=snapshot)["components"]


def test_peers_exclude_subject_and_other_periods():
    rows = [
        {
            "公司代號": str(i),
            "年度": "114",
            "季別": "1",
            "資產總計": 100,
            "權益總計": i,
            "負債總計": 100 - i,
        }
        for i in range(1010, 1017)
    ]
    for i, row in enumerate(rows):
        row["權益總計"], row["負債總計"] = i, 100 - i
    rows[-1]["季別"] = "2"
    peers = official_financials._financial_peers(rows, (2025, 1), "1010")
    assert peers == {"count": 5, "median_equity_ratio": 0.03}
    assert (
        official_financials._financial_peers(rows[:5], (2025, 1), "1010")[
            "median_equity_ratio"
        ]
        is None
    )


def test_nav_price_is_matched_to_daily_close_and_uses_taipei_date():
    prices = {
        "1y": {
            "df": pd.DataFrame({"close": [102]}, index=pd.to_datetime(["2025-03-10"]))
        }
    }
    basic = {"nav_price": 100, "current_price": 120}
    today = date(2025, 3, 11)
    good = align_nav(basic, {"navPriceDate": "2025-03-09T17:00:00Z"}, prices, today)
    assert good["nav_date"] == "2025-03-10" and good["premium_pct"] == 2
    for info in [
        {"regularMarketTime": "2025-03-10"},
        {"navPriceDate": "2025-03-07"},
        {"navPriceDate": "2025-03-10", "_price_stale": True},
        {"navPriceDate": "2025-03-15"},
        {"navPriceDate": "2025-03-10", "currency": "USD"},
    ]:
        stale = align_nav(basic, info, prices, today)
        assert stale["premium_pct"] is None
        assert (
            assess_etf_structure(stale)["components"]["premium_discount"]["score"]
            is None
        )


def test_news_context_handles_negation_costs_and_mixed_evidence():
    for title, expected in [
        ("聯電虧損收斂", "positive"),
        ("聯電虧損擴大", "negative"),
        ("聯電成長放緩", "negative"),
        ("聯電成長率下滑", "negative"),
        ("台積電獲利下滑", "negative"),
        ("台積電營業成本增加", "negative"),
        ("台積電沒有衰退", "neutral"),
        ("台積電否認裁員傳聞", "neutral"),
        ("聯電營收年增但毛利率下滑", "neutral"),
        ("聯電轉虧為盈", "positive"),
        ("聯電未能創新高", "neutral"),
        ("TSMC profits rise", "positive"),
    ]:
        assert classify_sentiment(title) == expected, title
    assert sentiment_context("聯電虧損收斂")[2] == "虧損收斂"


def test_industry_and_unattributed_items_do_not_move_company_counts():
    provider = Mock()
    provider.name = "test"
    provider.search.return_value = [
        NewsItem(title="台積電獲利成長", url="https://one.test/"),
        NewsItem(title="台積電獲利成長", url="https://two.test/"),
        NewsItem(title="同業獲利下滑", summary="台積電"),
        NewsItem(title="台積電產業虧損", is_fallback=True),
    ]
    service = NewsAggregator()
    service.providers = [provider]
    result = service.collect({"name": "台積電", "stock_id": "2330"})
    assert result["total"] == 3
    assert result["sentiment"] == {"positive": 1, "negative": 0, "neutral": 0}


def test_historical_pe_excludes_all_windows_containing_suspect_eps():
    rows = [{"year": 2023 + i // 4, "quarter": i % 4 + 1, "eps": 1} for i in range(9)]
    for annotation in ({"eps_conflict": 2}, {"status": "stale"}):
        rows[4] = {**rows[4], **annotation}
        ttm, _ = _calc_ttm_eps(rows)
        assert ttm == {(2023, 4): 4, (2025, 1): 4}
        rows[4].pop("eps_conflict", None)


def test_missing_middle_month_is_recovered_only_for_display():
    rows = [
        {
            "year": 2024 + i // 12,
            "month": i % 12 + 1,
            "revenue": 13000,
            "status": "official",
            "observed_at": "sample",
            "fetched_at": "sample",
        }
        for i in range(24)
    ]
    with (
        patch.object(availability, "cache_get", return_value=rows),
        patch.object(availability, "cache_set") as store,
    ):
        restored = availability.reconcile("TEST", "revenue", rows[:10] + rows[11:])
        assert len(restored) == 24 and restored[10]["status"] == "stale"
        assert assess_revenue_growth(restored, {})["prediction"] is None
        assert not store.called
    for day in ("2026-03-01", "2025-11-30"):
        assert (
            assess_revenue_growth(rows, {"price_date": day})["status"] == "stale_inputs"
        )
    assert (
        assess_revenue_growth(rows, {"price_date": "2026-02-01"})["prediction"]
        is not None
    )


def test_undated_premium_cannot_affect_etf_screen():
    result = assess_etf_structure({"premium_pct": 0.5})
    assert result["components"]["premium_discount"]["score"] is None
    matched = assess_etf_structure({"premium_pct": 0.5, "nav_status": "matched"})
    assert matched["components"]["premium_discount"]["score"] == 94


def test_daily_fund_publication_keeps_only_exact_twd_codes_and_unique_latest_values():
    sample = (
        "日期,基金代號,受益憑證代號,幣別,基金淨值\n"
        "114/03/10,OTHER,0050,新臺幣,100.5\n"
        "20250309,OTHER,0050,新臺幣,90\n"
        "1140310,0050,,新臺幣,55\n"
        "1140310,OTHER,0050,USD,9\n"
        "1140310,OTHER,00679B,TWD,33\n"
        "1140310,OTHER,00878,新台幣,12\n"
        "1140310,OTHER,00878,新台幣,14\n"
    )
    for encoding in ("cp950", "utf-8-sig"):
        result = etf_nav._parse_fund_nav(sample.encode(encoding))
        assert result == {
            "0050": {"nav_date": "2025-03-10", "nav_price": 100.5},
            "00679B": {"nav_date": "2025-03-10", "nav_price": 33},
        }
    assert not etf_nav._parse_fund_nav(sample.replace("幣別", "類別").encode())


def test_nav_value_is_bound_to_its_own_date_and_source():
    frame = pd.DataFrame({"close": [105]}, index=pd.to_datetime(["2025-03-10"]))
    prices = {"1y": {"df": frame}}
    today = date(2025, 3, 11)
    published = {"nav_price": 100, "nav_date": "2025-03-10"}
    basic = {"nav_price": 80}
    with patch.object(etf_nav, "_published_nav", return_value=published):
        good = etf_nav.resolve_nav(
            "0050", basic, {"navDate": "2025-03-09"}, prices, today
        )
        assert good["nav_source"] == "SITCA" and good["premium_pct"] == 5
        assert good["nav_price"] == 100 and good["nav_close"] == 105
        published["nav_date"] = "2025-03-09"
        missed = etf_nav.resolve_nav("0050", basic, {}, prices, today)
        assert missed["nav_status"] == "mismatch" and missed["premium_pct"] is None
        fallback = etf_nav.resolve_nav(
            "0050", basic, {"navDate": "2025-03-10"}, prices, today
        )
        assert (
            fallback["nav_source"] == "Yahoo Finance"
            and fallback["premium_pct"] == 31.25
        )


def test_fund_feed_outage_is_cached_and_does_not_create_an_inferred_nav_date():
    import requests

    with (
        patch.object(etf_nav, "cache_get", side_effect=[None, {}]),
        patch.object(etf_nav, "cache_set") as save,
        patch.object(etf_nav.requests, "get", side_effect=requests.Timeout) as get,
    ):
        for symbol in ("0050", "0056"):
            result = etf_nav.resolve_nav(symbol, {"nav_price": 100}, {}, {})
            assert result["nav_status"] == "undated" and result["premium_pct"] is None
        assert get.call_count == save.call_count == 1


def test_yahoo_missing_rows_and_invalid_quotes_do_not_escape_the_snapshot():
    with patch("services.market_snapshot.yf.Ticker") as ticker:
        ticker.return_value.info = {
            "currentPrice": "N/A",
            "regularMarketPrice": "105",
            "navPrice": -1,
            "previousClose": float("nan"),
            "grossMargins": 0,
            "earningsGrowth": -0.2,
        }
        ticker.return_value.history.side_effect = [
            None,
            pd.DataFrame(
                {"Dividends": ["--", "0.5"]},
                index=pd.date_range("2025-06-01", periods=2),
            ),
        ]
        snapshot = MarketDataSnapshot("0050", "上市")
        assert snapshot.info() == {
            "regularMarketPrice": 105,
            "grossMargins": 0,
            "earningsGrowth": -0.2,
        }
        assert snapshot.history(period="1y").empty
        history = snapshot.history(period="10y")
        assert history["Dividends"].dropna().tolist() == [0.5]
