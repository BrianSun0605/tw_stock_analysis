"""Financial-feed and degraded-analysis regressions. No live HTTP requests."""

import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from models.safety_model import assess_company_safety
from services import analysis
from stock import data, finmind, mops_history
from stock import official_financials as official


def response(payload):
    return Mock(json=Mock(return_value=payload))


class FinancialRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(official, "_SOURCE_DIR", directory))
        self.enterContext(patch.object(analysis, "TASK_ARTIFACT_DIR", directory))
        self.get = self.enterContext(patch.object(official.requests, "get"))
        self.meta = {
            "出表日期": "1151215",
            "年度": "115",
            "季別": "3",
            "公司代號": "1409",
        }

    def test_mim_income_alias_and_zero_survive_unrelated_bad_table(self):
        income = {**self.meta, "收入": "33,537,396", "基本每股盈餘(元)": "1.96"}
        balance = {**self.meta, "資產總額": 259719513, "流動負債": 0}
        self.get.side_effect = [
            response([]),
            response([income]),
            response([]),
            response([balance]),
        ]
        report = official.get_official_financials("1409", "上市", {"name": "新纖"})
        self.assertEqual(report["report_type"], "mim")
        self.assertEqual(report["observed_at"], "2026-Q3")
        self.assertEqual(report["fields"]["totalRevenue"], 33537396000)
        self.assertEqual(report["fields"]["currentLiabilities"], 0)
        self.assertEqual(report["official_cumulative_eps"]["value"], 1.96)

    def test_emerging_uses_separate_tables_and_handles_bilingual_keys(self):
        meta = {
            "Date": "1151215",
            "Year": 2026,
            "Quarter": "Q3",
            "SecuritiesCompanyCode": "1260",
        }
        income = {**meta, "營業收入": "100", "營業利益(損失)": "(2)"}
        balance = {**meta, "資產總計": "2,000"}
        self.get.side_effect = [
            response({"fields": list(income), "data": [list(income.values())]}),
            response({"data": [balance]}),
        ]
        report = official.get_official_financials("1260", "興櫃", {})
        self.assertEqual(report["fields"]["operatingIncome"], -2000)
        self.assertIn("t187ap06_U_ci", report["source_urls"]["income"])
        self.assertIn("t187ap07_U_ci", report["source_urls"]["balance"])

    def test_broker_parent_profit_and_equity_prefer_parent_fields(self):
        income = {
            **self.meta,
            "收益": 90,
            "營業利益": 10,
            "淨利（損）歸屬於母公司業主": 5,
            "本期淨利（淨損）": 8,
        }
        balance = {
            **self.meta,
            "資產總計": 120,
            "歸屬於母公司業主權益合計": 35,
            "權益總計": 40,
            "保留盈餘（或累積虧損）": -4,
        }
        self.get.side_effect = [response([income]), response([balance])]
        report = official.get_official_financials("1409", "上市", {"industry": "證券"})
        self.assertEqual(report["fields"]["netIncomeToCommon"], 5000)
        self.assertEqual(report["fields"]["stockholdersEquity"], 35000)
        self.assertEqual(report["fields"]["retainedEarnings"], -4000)

    def test_mismatched_statements_rejected(self):
        self.get.side_effect = [
            response([{**self.meta, "營業收入": "100"}]),
            response([{**self.meta, "資產總額": "50", "季別": "2"}]),
        ]
        with self.assertRaisesRegex(official.OfficialSchemaError, "期間不一致"):
            official.get_official_financials("1409", "上市", {})

    def test_revenue_latest_period_zero_and_unicode_keys(self):
        latest = {
            **self.meta,
            "資料年月": "2026/11",
            " 營業收入－當月營收 ": 0,
            "營業收入-去年同月增減（％）": -100,
        }
        self.get.return_value = response([{**latest, "資料年月": "11510"}, latest])
        row = official.get_official_revenue("1409", "興櫃")[0]
        self.assertIn("t187ap05_R", row["source_url"])
        self.assertEqual(row["observed_at"], "2026-11")
        self.assertEqual(row["revenue"], 0)
        self.assertEqual(row["yoy"], -100)

    def test_corrupt_table_or_nonfinite_value_is_not_accepted(self):
        for value in ("NaN", "Infinity", "1,23", "--", True):
            self.assertIsNone(official._number(value))
        for payload in (
            {"fields": ["x"], "data": [[1, 2]]},
            [{"x": 1}, {"y": 2}],
            [{"x ": "1", "x": "2"}],
        ):
            with self.assertRaises(official.OfficialSchemaError):
                official._validate_rows(payload, "url", [("x",)])

    def test_error_retry_and_old_failure_cache_migration(self):
        now = official._now()
        official._write_state(
            "url",
            {
                "schema_version": 1,
                "last_attempt_at": now.isoformat(),
                "error_type": "schema",
                "last_error": "old",
            },
        )
        self.get.side_effect = [response([]), response([{"x": 1}])]
        with self.assertRaises(official.OfficialSchemaError):
            official._load_dataset("url", [("x",)])
        with self.assertRaises(official.OfficialSchemaError):
            official._load_dataset("url", [("x",)])
        self.assertEqual(self.get.call_count, 1)
        later = now + timedelta(minutes=11)
        with patch.object(official, "_now", return_value=later):
            self.assertEqual(official._load_dataset("url", [("x",)]).rows, [{"x": 1}])

    def test_mops_preserves_valid_months_and_skips_latest_download(self):
        def archive(market, year, month):
            if (year, month) == (2026, 10):
                raise official.OfficialSchemaError("missing")
            self.assertNotEqual((year, month), (2026, 11))
            return {"1409": 200}

        latest = {"year": 2026, "month": 11, "revenue": 300, "status": "stale"}
        with (
            patch.object(mops_history, "_archive_month", side_effect=archive),
            patch.object(mops_history, "cache_get", return_value=None),
        ):
            rows = mops_history.get_monthly_revenue_history(
                "1409", end_year=2026, end_month=11, market="上市", latest_record=latest
            )
        self.assertEqual(len(rows), 23)
        self.assertIsNone(rows[-1]["mom"])
        self.assertEqual(rows[-1]["yoy"], 50)
        self.assertEqual(rows[-1]["status"], "stale")

    def test_mops_encodings_and_denial(self):
        for encoding in ("cp950", "utf-8-sig"):
            raw = "營收測試".encode(encoding)
            self.assertEqual(mops_history.decode_archive(raw, "url"), "營收測試")
        with self.assertRaises(official.OfficialNetworkError):
            mops_history.decode_archive(b"FOR SECURITY REASONS", "url")

    def test_finmind_invalid_status_and_wrong_issuer(self):
        self.get.return_value = response({"status": "busy"})
        with self.assertRaises(finmind.FinMindSourceError):
            finmind._fetch_dataset("1409", "test", start_date="2026-01-01")
        rows = [{"stock_id": "1409"}, {"stock_id": "2330"}]
        self.get.return_value = response({"status": 200, "data": rows})
        self.assertEqual(
            finmind._fetch_dataset("1409", "test", start_date="2026-01-01"), rows[:1]
        )

    def test_schema_error_uses_labelled_fallback(self):
        fallback = [{"year": 2026, "month": 11, "revenue": 120, "status": "fallback"}]
        with (
            patch.object(
                data, "get_official_revenue", side_effect=official.OfficialSchemaError
            ),
            patch.object(data, "ALLOW_HISTOCK_SCRAPING", False),
            patch.object(
                data, "get_finmind_monthly_revenue_history", return_value=fallback
            ),
            patch.object(data, "_plot_revenue_chart", return_value=None),
        ):
            self.assertEqual(data.get_revenue_data("1409", "上市")[0], fallback)

    def test_annualize_flows_only(self):
        for quarter in range(1, 5):
            fields = {
                "totalAssets": 1000,
                "currentAssets": 500,
                "currentLiabilities": 200,
                "retainedEarnings": 100,
                "totalLiabilities": 500,
                "operatingIncome": 25 * quarter,
                "totalRevenue": 250 * quarter,
            }
            result = assess_company_safety(
                {},
                {"marketCap": 500},
                financial_snapshot={
                    "quarter": quarter,
                    "observed_at": f"2026-Q{quarter}",
                    "fields": fields,
                },
            )
            self.assertEqual(result["score"], 2.43)
            self.assertEqual(result["components"]["sales_to_assets"]["value"], 1)

    def test_partial_service_result_without_eps_or_financials(self):
        snapshot = Mock(created_at="2026-12-15")
        snapshot.balance_sheet.side_effect = TimeoutError
        snapshot.financials.side_effect = TimeoutError
        stock = {"stock_id": "1409", "market": "上市", "asset_type": "stock"}
        price = {"1y": {"df": SimpleNamespace(empty=False)}}
        self.enterContext(
            patch.multiple(
                analysis,
                _resolve_stock=Mock(return_value=stock),
                MarketDataSnapshot=Mock(return_value=snapshot),
                get_basic_stock_info=Mock(return_value={"current_price": 20}),
                get_price_data=Mock(return_value=(price, {})),
                get_official_financials=Mock(
                    side_effect=official.OfficialSchemaError("bad")
                ),
                get_revenue_data=Mock(return_value=([], None)),
                get_eps_data=Mock(return_value=([], None)),
                _price_date=Mock(return_value="2026-12-15"),
                ValuationAnalyzer=Mock(
                    return_value=Mock(full_analysis=Mock(return_value={}))
                ),
                get_dividend_data=Mock(return_value={}),
                get_calendar_events=Mock(return_value={}),
                get_peers_comparison=Mock(return_value=[]),
            )
        )
        result = analysis.analyze("1409", generate_report=False, include_news=False)
        quality = result.preview["data_quality"]
        self.assertEqual(quality["official_financial_status"], "unavailable")
        self.assertEqual(quality["official_financial_note"], "bad")
        self.assertIsNone(result.preview["eps"])
        self.assertIsNone(result.preview["model_assessments"]["growth"]["prediction"])
        self.assertIsNone(result.preview["model_assessments"]["safety"]["rating"])

    def test_daily_prices_validate_dates_ranges_and_stock_id(self):
        today = finmind.date.today().isoformat()
        good = {"stock_id": "1409", "date": today, "min": 2, "max": 4, "close": 3}
        rows = [
            good,
            {**good, "stock_id": "2330", "close": 4},
            {**good, "close": 10},
            {**good, "date": "bad"},
        ]
        self.get.return_value = response({"status": 200, "data": rows})
        prices = finmind.get_daily_prices("1409")
        self.assertEqual(len(prices), 1)
        self.assertEqual(prices[0]["close"], 3)

    def test_official_etf_nav_never_becomes_market_price(self):
        snapshot = Mock()
        snapshot.info.return_value = {"navPrice": 22, "totalAssets": None}
        info = data.get_basic_stock_info(
            "0050", {"asset_type": "etf", "aum": 1000}, snapshot=snapshot
        )
        self.assertNotIn("current_price", info)
        self.assertEqual(info["nav_price"], 22)
        self.assertEqual(info["total_assets"], 1000)

    def test_empty_numeric_refresh_retains_old_valid_revenue(self):
        row = {**self.meta, "資料年月": "11511", "營業收入-當月營收": "300"}
        self.get.side_effect = [
            response([row]),
            response([{**row, "營業收入-當月營收": "NaN"}]),
        ]
        first = official.get_official_revenue("1409", "上市")[0]
        later = official._now() + timedelta(days=2)
        with patch.object(official, "_now", return_value=later):
            stale = official.get_official_revenue("1409", "上市")[0]
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["fetched_at"], first["fetched_at"])
        self.assertEqual(stale["revenue"], 300)
