import math

import numpy as np
import pandas as pd
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


from valuation.annual import annual_inputs, quality_signals


MIN_SCORE_COVERAGE = 0.70
MIN_PE_DAYS = 60


# ═══════════════════════════════════════════════════
# 輔助函數
# ═══════════════════════════════════════════════════


def _quarter_ordinal(year: int, quarter: int) -> int:
    return year * 4 + quarter - 1


def _is_consecutive_quarters(window: List[Dict[str, Any]]) -> bool:
    if not window:
        return False
    ordinals = [
        _quarter_ordinal(int(item["year"]), int(item["quarter"])) for item in window
    ]
    return all(
        current - previous == 1 for previous, current in zip(ordinals, ordinals[1:])
    )


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError, TypeError):
        return None
    return number if math.isfinite(number) else None


def _calc_ttm_eps(
    eps_data: List[Dict[str, Any]],
) -> Tuple[Dict[Tuple[int, int], float], List[Dict[str, Any]]]:
    valid = [
        item
        for item in eps_data
        if item.get("year") is not None
        and item.get("quarter") in (1, 2, 3, 4)
        and _number(item.get("eps")) is not None
    ]
    by_quarter = {}
    excluded = set()
    for item in valid:
        key = (int(item["year"]), int(item["quarter"]))
        value = float(item["eps"])
        if key in by_quarter and by_quarter[key] != value:
            return {}, []  # No basis to select between conflicting restatements.
        if "eps_conflict" in item or item.get("status") == "stale":
            excluded.add(key)
        by_quarter[key] = value
    eps_sorted = [
        {"year": year, "quarter": quarter, "eps": value}
        for (year, quarter), value in sorted(by_quarter.items())
    ]
    ttm_map: Dict[Tuple[int, int], float] = {}
    for i in range(len(eps_sorted)):
        if i >= 3:
            window = eps_sorted[i - 3 : i + 1]
            if not _is_consecutive_quarters(window) or any(
                (q["year"], q["quarter"]) in excluded for q in window
            ):
                continue
            ttm = sum(float(item["eps"]) for item in window)
            q = eps_sorted[i]
            ttm_map[(q["year"], q["quarter"])] = round(ttm, 4)
    return ttm_map, eps_sorted


def _filing_available_date(year: int, quarter: int) -> datetime:
    """Return a conservative public-availability date for quarterly results."""
    if quarter == 1:
        return datetime(year, 5, 15)
    if quarter == 2:
        return datetime(year, 8, 14)
    if quarter == 3:
        return datetime(year, 11, 14)
    return datetime(year + 1, 3, 31)


def _get_ttm_for_date(
    dt: datetime,
    ttm_map: Dict[Tuple[int, int], float],
    eps_sorted: List[Dict[str, Any]],
) -> Optional[float]:
    comparable_dt = dt.replace(tzinfo=None)
    # A missing filing breaks the chain. Do not carry an old profitable
    # window forward indefinitely through a gap in quarterly data.
    for year in (comparable_dt.year, comparable_dt.year - 1, comparable_dt.year - 2):
        for quarter in (4, 3, 2, 1):
            if _filing_available_date(year, quarter) <= comparable_dt:
                return ttm_map.get((year, quarter))
    return None


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _safe_get(info: Dict[str, Any], key: str, default: Any = None) -> Any:
    """安全取值，若 key 不在或值為 None 則回傳 default。"""
    val = info.get(key)
    if key in {"sector", "industry"}:
        return val or default
    return _number(val) if val is not None else default


# ═══════════════════════════════════════════════════
# 主分析類別
# ═══════════════════════════════════════════════════


class ValuationAnalyzer:
    """台股估值分析引擎 — 整合傳統估值 + 多因子評分 + 風險預警。

    提供七大分析模組：
      1. 合理價區間 (歷史 PE 分位 × 近四季 EPS)
      2. 價格相對中位數情境的差距
      3. PEG 與 EPS 成長
      4. 營收成長評估
      5. 健康度評分 (7 維度)
      6. 多因子品質評分 (Piotroski / Altman / Graham)
      7. 風險預警 (12+ 信號)
    """

    BS_MAP = {
        "totalAssets": "Total Assets",
        "currentAssets": "Current Assets",
        "currentLiabilities": "Current Liabilities",
        "retainedEarnings": "Retained Earnings",
        "totalLiabilities": "Total Liabilities Net Minority Interest",
        "stockholdersEquity": "Stockholders Equity",
        "totalDebt": "Total Debt",
        "sharesOutstanding": "Ordinary Shares Number",
        "workingCapital": "Working Capital",
        "netReceivables": "Accounts Receivable",
        "inventory": "Inventory",
        "currentDebt": "Current Debt",
    }
    FIN_MAP = {
        "totalRevenue": "Total Revenue",
        "operatingIncome": "Operating Income",
        "grossProfit": "Gross Profit",
        "netIncomeToCommon": "Net Income Common Stockholders",
        "ebit": "EBIT",
    }

    def __init__(
        self,
        stock_id: str,
        eps_data: List[Dict[str, Any]],
        price_data: Dict[str, Any],
        revenue_data: List[Dict[str, Any]],
        stock_info: Dict[str, Any],
        price_info: Dict[str, Any],
        balance_sheet: Optional["pd.DataFrame"] = None,
        financials: Optional["pd.DataFrame"] = None,
        cashflow: Optional["pd.DataFrame"] = None,
    ):
        self.stock_id = stock_id
        self.eps_data = sorted(
            eps_data or [],
            key=lambda item: (int(item.get("year") or 0), int(item.get("quarter") or 0)),
        )
        self.price_data = price_data or {}
        self.revenue_data = revenue_data or []
        self.stock_info = stock_info or {}
        self.price_info = dict(price_info or {})
        self.price_info["_field_provenance"] = dict(
            self.price_info.get("_field_provenance") or {}
        )
        self.annual = annual_inputs(balance_sheet, financials, cashflow)
        self.is_etf = (
            stock_info.get("is_etf", False) if isinstance(stock_info, dict) else False
        )
        self._pe_percentiles: Dict[str, float] = {}
        self._populate_from_financials(balance_sheet, financials)
        self._compute()

    def _populate_from_financials(
        self, bs: Optional["pd.DataFrame"], fin: Optional["pd.DataFrame"]
    ) -> None:
        """用 yfinance 財報填補 price_info 缺失的欄位。

        yfinance 的 info dict 對台股不提供大部分資產負債表欄位，
        但 balance_sheet / financials DataFrame 有完整資料。
        """
        provenance = self.price_info.setdefault("_field_provenance", {})
        fetched_at = datetime.now().astimezone().isoformat()
        for frame, mapping, source in (
            (bs, self.BS_MAP, "balance_sheet"),
            (fin, self.FIN_MAP, "financials"),
        ):
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                continue
            dates = pd.to_datetime(frame.columns, errors="coerce")
            if dates.isna().all() or dates.has_duplicates:
                continue
            index = dates.argmax()
            for key, label in mapping.items():
                if self.price_info.get(key) is not None or label not in frame.index:
                    continue
                cell = frame.loc[label, frame.columns[index]]
                value = None if isinstance(cell, pd.Series) else _number(cell)
                if value is None:
                    continue
                self.price_info[key] = value
                provenance[key] = {
                    "value": value,
                    "source": f"Yahoo Finance {source}",
                    "observed_at": str(dates[index].date()),
                    "fetched_at": fetched_at,
                    "unit": "shares" if key == "sharesOutstanding" else "TWD",
                    "currency": None if key == "sharesOutstanding" else "TWD",
                    "status": "fallback",
                    "note": "官方 OpenAPI 未提供此欄位時使用。",
                }

    # ───────────────────────────
    # 內部初始化
    # ───────────────────────────

    def _compute(self) -> None:
        self.ttm_map, self.eps_sorted = _calc_ttm_eps(self.eps_data)

        df_1y = None
        if "1y" in self.price_data:
            df_1y = self.price_data["1y"].get("df")
        elif "6m" in self.price_data:
            df_1y = self.price_data["6m"].get("df")

        self._daily_prices = []
        self._price_series = pd.Series(dtype=float)
        self._daily_pe = []
        if df_1y is not None and not df_1y.empty:
            series_values = []
            series_index = []
            frame = df_1y.loc[~df_1y.index.duplicated(keep="last")].sort_index()
            for idx, row in frame.iterrows():
                dt = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
                price = _number(row.get("close", row.get("Close")))
                if price is None or price <= 0:
                    continue
                self._daily_prices.append(price)
                series_values.append(price)
                series_index.append(pd.Timestamp(idx))
                ttm = _get_ttm_for_date(dt, self.ttm_map, self.eps_sorted)
                if ttm and ttm > 0:
                    pe = price / ttm
                    self._daily_pe.append(pe)
            self._price_series = pd.Series(
                series_values, index=series_index, dtype=float
            ).sort_index()

        self._pe_arr = np.array(self._daily_pe) if self._daily_pe else np.array([])
        self._price_arr = (
            np.array(self._daily_prices) if self._daily_prices else np.array([])
        )

        if len(self._pe_arr) >= MIN_PE_DAYS:
            self._pe_percentiles = {
                "p5": float(np.percentile(self._pe_arr, 5)),
                "p10": float(np.percentile(self._pe_arr, 10)),
                "p25": float(np.percentile(self._pe_arr, 25)),
                "p50": float(np.percentile(self._pe_arr, 50)),
                "p75": float(np.percentile(self._pe_arr, 75)),
                "p90": float(np.percentile(self._pe_arr, 90)),
                "p95": float(np.percentile(self._pe_arr, 95)),
                "mean": float(np.mean(self._pe_arr)),
                "std": float(np.std(self._pe_arr)),
            }
        current_price = _number(self.price_info.get("currentPrice")) or 0
        if current_price < 0:
            current_price = 0
        if not current_price and len(self._price_arr) > 0:
            current_price = float(self._price_arr[-1])

        self.current_price = current_price
        self._eps_growth_rate = self._calc_eps_growth_rate()
        self.ttm_eps, self.ttm_source = self._current_ttm()
        if self.ttm_source != "quarterly_sum":
            self._eps_growth_rate = None
        self._quality = quality_signals(self.annual)
        if self.is_etf or self._is_financial:
            self._quality = {
                **quality_signals({}), "status": "not_applicable", "signals": []
            }

    def _current_ttm(self):
        if self.price_info.get("_price_stale") or any(
            row.get("status") == "stale" for row in self.eps_data[-4:]
        ):
            return None, "source_stale"
        if any("eps_conflict" in row for row in self.eps_data[-4:]):
            return None, "source_conflict"
        provider = _number(self.price_info.get("trailingEps"))
        if self.eps_sorted:
            latest = self.eps_sorted[-1]
            end = (latest["year"], latest["quarter"])
            as_of = pd.to_datetime(self.price_info.get("price_date"), errors="coerce")
            ordinal = _quarter_ordinal(*end)
            next_year, next_q = divmod(ordinal + 1, 4)
            if pd.notna(as_of) and as_of.date() >= _filing_available_date(
                next_year, next_q + 1
            ).date():
                return None, "stale"
            trailing = self.ttm_map.get(end)
            if trailing is not None:
                if provider is not None and provider <= 0 < trailing:
                    return None, "conflict"
                return trailing, "quarterly_sum"
        if provider is not None:
            return provider, "Yahoo Finance trailingEps"
        return None, "missing"

    # ═══════════════════════════════════════════
    # 模組 1：合理價區間（PE 歷史百分位法）
    # ═══════════════════════════════════════════

    def _earnings_check(self):
        """Non-overlapping four-quarter blocks ending in the same fiscal quarter."""
        if self.ttm_source != "quarterly_sum" or self.ttm_eps <= 0:
            return None
        blocks = []
        for years in range(1, 6):
            if any(
                "eps_conflict" in row or row.get("status") == "stale"
                for row in self.eps_data[-4 * years:]
            ):
                break
            window = self.eps_sorted[-4 * years:]
            if len(window) != 4 * years or not _is_consecutive_quarters(window):
                break
            blocks.append(round(sum(q["eps"] for q in window[:4]), 4))
        flags = []
        latest = self.eps_sorted[-4:]
        if max(q["eps"] for q in latest) / self.ttm_eps >= 0.40:
            flags.append("concentrated")
        if any(e <= 0 for e in blocks):
            flags.append("loss_year")
        if len(blocks) >= 2 and min(blocks) > 0 and max(blocks) / min(blocks) >= 2:
            flags.append("wide_range")
        normal = round(float(np.median(blocks)), 4) if len(blocks) >= 3 else None
        if normal and normal > 0 and abs(self.ttm_eps / normal - 1) >= 0.30:
            flags.append("deviation")
        return {"flags": flags, "years": len(blocks), "annual_eps": blocks, "median_eps": normal}

    def get_fair_price_range(self) -> Optional[Dict[str, Any]]:
        """Reprice trailing earnings at historical P/E quartiles without growth uplift."""
        ttm = self.ttm_eps
        if ttm is None or ttm <= 0 or self.is_etf:
            return None
        growth = self._eps_growth_rate
        result = {
            "ttm_eps": ttm,
            "ttm_source": self.ttm_source,
            "earnings_check": self._earnings_check(),
            "current_price": self.current_price,
            "current_pe": round(self.current_price / ttm, 2) if self.current_price else None,
            "sample_size": len(self._daily_pe),
            "eps_growth_rate": round(growth, 6) if growth is not None else None,
            "cheap": None,
            "fair": None,
            "expensive": None,
        }
        if not self._pe_percentiles:
            result["note"] = f"近一年可配對的正本益比少於 {MIN_PE_DAYS} 個交易日。"
            return result

        # Publish the actual multipliers used, so values can be reproduced.
        pe = {
            key: round(self._pe_percentiles[key], 4)
            for key in ("p25", "p50", "p75", "mean")
        }
        result.update({
            "pe_p25": pe["p25"],
            "pe_p50": pe["p50"],
            "pe_p75": pe["p75"],
            "pe_mean": pe["mean"],
            "pe_std": round(self._pe_percentiles["std"], 2),
            "historical_pe_percentiles": pe,
            "cheap": round(ttm * pe["p25"], 2),
            "fair": round(ttm * pe["p50"], 2),
            "expensive": round(ttm * pe["p75"], 2),
        })
        check = result["earnings_check"]
        if check and (check["median_eps"] or 0) > 0:
            check["median_price"] = round(check["median_eps"] * pe["p50"], 2)
        # A separate sensitivity check. Never silently replace reported EPS.
        if self.ttm_source == "quarterly_sum":
            largest = max(item["eps"] for item in self.eps_sorted[-4:])
            result["largest_quarter_pct"] = round(100 * largest / ttm, 2)
        if (
            len(self.eps_sorted) >= 8
            and self.ttm_source == "quarterly_sum"
            and check["years"] >= 2
            and _is_consecutive_quarters(self.eps_sorted[-8:])
        ):
            normalized = sum(item["eps"] for item in self.eps_sorted[-8:]) / 2
            if normalized > 0:
                result["two_year_eps"] = round(normalized, 4)
                result["two_year_price"] = round(result["two_year_eps"] * pe["p50"], 2)
        return result

    # ═══════════════════════════════════════════
    # 模組 2：相對中位數情境的價格差距
    # ═══════════════════════════════════════════

    def get_margin_of_safety(
        self, fair_price: Optional[float] = None
    ) -> Optional[Dict[str, Any]]:
        if fair_price is None:
            r = self.get_fair_price_range()
            if r and r.get("fair"):
                fair_price = r["fair"]
            else:
                return None
        if not self.current_price or self.current_price <= 0:
            return None
        if not math.isfinite(fair_price) or fair_price <= 0:
            return None
        return {
            "fair_price": fair_price,
            "current_price": self.current_price,
            "margin_of_safety_pct": round(
                (fair_price - self.current_price) / fair_price * 100, 1
            ),
        }

    def _estimate_volatility(self) -> Optional[float]:
        prices = self._price_series
        if len(prices) < 10:
            return None
        log_prices = np.log(prices[prices > 0])
        log_returns = log_prices.diff().dropna()
        day_gaps = (
            log_prices.index.to_series().diff().dt.total_seconds().div(86400).dropna()
        )
        normalized = log_returns / np.sqrt(
            day_gaps.reindex(log_returns.index).clip(lower=1)
        )
        normalized = normalized.replace([np.inf, -np.inf], np.nan).dropna()
        if len(normalized) < 5:
            return None
        return float(normalized.std(ddof=1) * np.sqrt(365))

    # ═══════════════════════════════════════════
    # 模組 3：PEG 與 EPS 成長
    # ═══════════════════════════════════════════

    def get_peg(self) -> Dict[str, Any]:
        ttm_eps = self.ttm_eps
        current_pe = None
        if self.current_price and ttm_eps and ttm_eps > 0:
            current_pe = self.current_price / ttm_eps

        eps_growth = self._eps_growth_rate
        growth_fields = {
            "eps_growth_rate": round(eps_growth, 4) if eps_growth is not None else None,
            "eps_growth_decimal": round(eps_growth, 4)
            if eps_growth is not None
            else None,
            "eps_growth_pct": round(eps_growth * 100, 2)
            if eps_growth is not None
            else None,
        }
        if not current_pe or current_pe <= 0:
            return {
                "peg": None,
                "pe": None,
                **growth_fields,
                "verdict": "本益比數據不足，無法計算 PEG",
            }
        if eps_growth is None:
            return {
                "peg": None,
                "pe": round(current_pe, 2),
                **growth_fields,
                "verdict": "需要兩組完整且連續的四季 EPS 才能計算成長率",
            }
        if eps_growth <= 0:
            return {
                "peg": None,
                "pe": round(current_pe, 2),
                **growth_fields,
                "verdict": "EPS 成長率為負或零，PEG 不具參考意義",
            }
        peg = round(current_pe / (eps_growth * 100), 2)
        verdict = "採過去兩組四季盈餘比較，無法推論未來成長。"
        return {
            "peg": peg,
            "pe": round(current_pe, 2),
            **growth_fields,
            "verdict": verdict,
        }

    def _calc_eps_growth_rate(self) -> Optional[float]:
        if len(self.eps_sorted) < 8 or any(
            "eps_conflict" in row or row.get("status") == "stale"
            for row in self.eps_data[-8:]
        ):
            return None
        window = self.eps_sorted[-8:]
        if not _is_consecutive_quarters(window):
            return None
        total_eps_prev4 = sum(float(e["eps"]) for e in window[:4])
        total_eps_last4 = sum(float(e["eps"]) for e in window[4:])
        if total_eps_prev4 > 0:
            return (total_eps_last4 / total_eps_prev4) - 1
        return None

    # ═══════════════════════════════════════════
    # 模組 4：營收成長評估
    # ═══════════════════════════════════════════

    def assess_revenue_growth(self) -> Optional[Dict[str, Any]]:
        records = sorted(
            [r for r in self.revenue_data if r.get("year") and r.get("month")],
            key=lambda r: (int(r["year"]), int(r["month"])),
        )
        observations = [
            r for r in records if r.get("yoy") is not None and r.get("status") != "stale"
        ]
        if len(observations) < 3:
            return None

        streak_values = []
        previous_ordinal = None
        for record in reversed(records):
            ordinal = int(record["year"]) * 12 + int(record["month"])
            if previous_ordinal is not None and previous_ordinal - ordinal != 1:
                break
            if record.get("yoy") is None or record.get("status") == "stale":
                break
            streak_values.append(float(record["yoy"]))
            previous_ordinal = ordinal
        yoy_arr = np.array(list(reversed(streak_values)))
        yoy_sma3 = self._sma(yoy_arr, 3) if len(yoy_arr) >= 3 else []
        yoy_sma6 = self._sma(yoy_arr, 6) if len(yoy_arr) >= 6 else []
        avg_yoy = float(np.mean([r["yoy"] for r in observations]))
        avg_recent_yoy = float(np.mean(yoy_arr[-3:])) if len(yoy_arr) >= 3 else None
        consecutive_positive = self._count_consecutive_positive(
            np.array(list(reversed(streak_values)))
        )
        consecutive_negative = self._count_consecutive_negative(
            np.array(list(reversed(streak_values)))
        )

        slope = None
        if len(yoy_arr) >= 6:
            slope = float(np.polyfit(np.arange(len(yoy_arr)), yoy_arr, 1)[0])

        accelerating = False
        decelerating = False
        if len(yoy_sma3) >= 2:
            change = yoy_sma3[-1] - yoy_sma3[-2]
            accelerating = change > 1.0
            decelerating = change < -1.0

        return {
            "avg_yoy_pct": round(avg_yoy, 1),
            "avg_recent_yoy_pct": round(avg_recent_yoy, 1)
            if avg_recent_yoy is not None
            else None,
            "sma3": [round(v, 1) for v in yoy_sma3],
            "sma6": [round(v, 1) for v in yoy_sma6] if yoy_sma6 else [],
            "consecutive_positive_months": consecutive_positive,
            "consecutive_negative_months": consecutive_negative,
            "trend_slope": round(slope, 3) if slope is not None else None,
            "accelerating": accelerating,
            "decelerating": decelerating,
            "stable": not accelerating and not decelerating,
        }

    def _sma(self, arr, window):
        if len(arr) < window:
            return list(arr)
        return [
            float(np.mean(arr[i - window : i])) for i in range(window, len(arr) + 1)
        ]

    def _count_consecutive_positive(self, arr):
        count = 0
        for v in reversed(arr):
            if v > 0:
                count += 1
            else:
                break
        return count

    def _count_consecutive_negative(self, arr):
        count = 0
        for v in reversed(arr):
            if v < 0:
                count += 1
            else:
                break
        return count

    # ═════════════════════════════════════════════════════════
    # 模組 5：健康度評分（7 維度，0–100）
    # ═════════════════════════════════════════════════════════
    #
    # 原有 5 維度 + 新增「品質力」(Quality) + 「現金流」(Cash Flow)
    #
    #  維度         權重   核心指標
    # ──────────────────────────────────────
    #  成長性        22%   營收 YoY、EPS 成長、盈餘成長
    #  估值          20%   目前 PE 與歷史中位數比較
    #  獲利能力      18%   ROE、利潤率、ROA
    #  品質力        15%   Piotroski F-Score 轉換、盈餘品質
    #  動能          12%   3m/6m 價格動能
    #  穩定性        8%    波動率、負債比
    #  現金流        5%    FCF 收益率、營運現金流 vs 淨利
    # ═════════════════════════════════════════════════════════

    def calculate_health_score(self) -> Dict[str, Any]:
        """Return a score only when enough weighted inputs exist for a useful summary."""
        valuation = self._valuation_component(self.get_fair_price_range())
        peg = self.get_peg()
        rev = self.assess_revenue_growth()
        has_price_momentum = any(
            frame is not None and len(frame) >= 2
            for frame in (
                self.price_data.get("3m", {}).get("df"),
                self.price_data.get("6m", {}).get("df"),
            )
        )
        definitions = {
            "growth": (
                0.22,
                (rev or {}).get("avg_recent_yoy_pct") is not None
                or _safe_get(self.price_info, "earningsGrowth") is not None
                or peg.get("eps_growth_rate") is not None,
                self._score_growth(rev, peg),
            ),
            "valuation": (0.20, valuation["score"] is not None, valuation["score"]),
            "profitability": (
                0.18,
                any(
                    _safe_get(self.price_info, key) is not None
                    for key in ("returnOnEquity", "profitMargins", "returnOnAssets")
                ),
                self._score_profitability(),
            ),
            "quality": (
                0.15,
                self._calc_piotroski_f_score() is not None
                or self._cash_conversion() is not None,
                self._score_quality(),
            ),
            "momentum": (
                0.12, has_price_momentum and not self.price_info.get("_price_stale"),
                self._score_momentum(),
            ),
            "stability": (
                0.08,
                len(self._price_series) >= 10
                or _safe_get(self.price_info, "debtToEquity") is not None,
                self._score_stability(),
            ),
            "cashflow": (
                0.05,
                _safe_get(self.price_info, "freeCashflow") is not None
                or _safe_get(self.price_info, "operatingCashflow") is not None,
                self._score_cashflow(),
            ),
        }
        available_weight = sum(
            weight for weight, available, _ in definitions.values() if available
        )
        coverage = round(available_weight, 2)
        components = {
            name: {
                "score": round(score, 1) if available else None,
                "weight": f"{weight * 100:.0f}%",
                "status": "available" if available else "unavailable",
            }
            for name, (weight, available, score) in definitions.items()
        }
        components["valuation"].update(
            {key: value for key, value in valuation.items() if key != "score"}
        )
        if coverage < MIN_SCORE_COVERAGE:
            return {
                "total_score": None,
                "level": "資料不足",
                "coverage": coverage,
                "components": components,
            }
        total = round(
            sum(
                score * weight
                for weight, available, score in definitions.values()
                if available
            )
            / available_weight,
            1,
        )
        level = "良好" if total >= 70 else "普通" if total >= 45 else "需謹慎"
        return {
            "total_score": total,
            "level": level,
            "coverage": coverage,
            "components": components,
        }

    def _score_growth(self, rev, peg) -> float:
        """依營收年增、營收動能與獲利成長計分。"""
        score = 50.0

        if rev and rev.get("avg_recent_yoy_pct") is not None:
            yoy = rev["avg_recent_yoy_pct"]
            score += _clamp(yoy * 1.2, -30, 35)

            if rev.get("accelerating"):
                score += 12
            elif rev.get("decelerating"):
                score -= 12

            pos = rev.get("consecutive_positive_months", 0)
            neg = rev.get("consecutive_negative_months", 0)
            if pos >= 6:
                score += 10
            elif pos >= 3:
                score += 5
            if neg >= 2:
                score -= 15

        # Count earnings growth once. PEG already includes the price multiple.
        eg = peg.get("eps_growth_rate")
        if eg is None:
            eg = _safe_get(self.price_info, "earningsGrowth")
        if eg is not None:
            score += _clamp(eg * 30, -10, 15)

        return _clamp(score, 0, 100)

    def _valuation_status(self) -> str:
        """The price scenarios and health component share the same data checks."""
        if self.ttm_eps is None:
            return self.ttm_source
        if self.ttm_eps <= 0:
            return "nonpositive"
        if self.current_price <= 0:
            return "missing_price"
        if not self._pe_percentiles:
            return "short_history"
        return "available"

    def _valuation_component(self, fair):
        """Compare P/E with the stock's own history, guarding against EPS spikes."""
        days = len(self._daily_pe)

        def skip(reason, zh, en):
            return {
                "score": None, "reason": reason, "sample_size": days,
                "note": zh, "note_en": en,
            }

        status = self._valuation_status()
        if status != "available":
            messages = {
                "source_stale": ("行情或 EPS 為舊快取。", "Price or EPS is stale."),
                "source_conflict": ("單季 EPS 來源不一致。", "Quarterly EPS sources disagree."),
                "conflict": ("近四季 EPS 正負號不一致。", "Trailing EPS sources disagree on the sign."),
                "nonpositive": ("近四季 EPS ≤ 0，本益比不適用。", "Trailing EPS is zero or negative."),
                "stale": ("缺少已到申報期限的最新季報。", "The latest filing is overdue."),
                "missing_price": ("缺少有效股價。", "No valid price."),
                "short_history": (
                    f"近一年僅有 {days} 個有效本益比交易日，至少需 {MIN_PE_DAYS} 日。",
                    f"Only {days} valid P/E days in the past year. At least {MIN_PE_DAYS} required.",
                ),
                "missing": ("無法取得近四季 EPS。", "Trailing EPS is missing."),
            }
            return skip(status, *messages.get(status, messages["missing"]))
        if not fair or not fair.get("current_pe") or not fair.get("pe_p50"):
            return skip("invalid_pe", "無法取得有效本益比。", "No usable P/E multiple.")

        check = fair.get("earnings_check") or {}
        flags = check.get("flags", [])
        basis = "trailing_eps"
        eps = fair["ttm_eps"]
        pe = fair["current_pe"]
        zh, en = "近四季 EPS", "Trailing EPS"
        # A rising multi-year trend can trigger both wide_range and deviation.
        # Only a concentrated quarter or a loss year requires a second EPS basis.
        if "concentrated" in flags or "loss_year" in flags:
            years = check["years"]
            baseline = check.get("median_eps")
            if years == 2 and min(check["annual_eps"]) > 0:
                baseline = fair.get("two_year_eps")
            if not baseline or baseline <= 0:
                return skip(
                    "no_positive_baseline",
                    "獲利集中或曾有年度虧損，缺少可供比對的正值跨年 EPS。",
                    "Concentrated earnings or a loss year with no positive multi-year EPS baseline.",
                )
            # Older, higher earnings must never boost the score after a decline.
            if baseline < eps:
                eps = baseline
                pe = round(self.current_price / eps, 2)
                if years == 2:
                    basis = "two_year_eps"
                    zh, en = "兩年平均 EPS", "Two-year mean EPS"
                else:
                    basis = "median_eps"
                    zh, en = f"近 {years} 年 EPS 中位數", f"{years}-year median EPS"

        median = fair["pe_p50"]
        ratio = pe / median
        if ratio <= 1:
            score = 50 + 45 * (1 - ratio)
        else:
            score = 50 - 25 * (ratio - 1) - 5 * max(0, ratio - 2)
        return {
            "score": _clamp(score, 10, 100),
            "basis": basis, "eps_used": eps, "pe_used": pe, "pe_p50": median,
            "sample_size": days,
            "note": f"依{zh} {eps:g} 元計算，本益比 {pe:g} 倍，歷史中位數 {median:g} 倍。",
            "note_en": f"{en} {eps:g} TWD. Scoring P/E {pe:g}x vs historical median {median:g}x.",
        }

    def _score_profitability(self) -> float:
        """Profitability score based on comparable ratios, not absolute EPS."""
        score = 50.0
        for key, multiplier, cap in (
            ("returnOnEquity", 1.5, 30),
            ("profitMargins", 0.8, 15),
            ("returnOnAssets", 1.0, 10),
        ):
            value = _safe_get(self.price_info, key)
            if value is not None:
                score += _clamp(value * 100 * multiplier, -cap, cap)
        return _clamp(score, 0, 100)

    def _cash_conversion(self):
        if self._is_financial or self.is_etf:
            return None
        if self.annual and self.annual["latest"]["ocf"] is not None:
            annual = self.annual["latest"]
            income, cash = annual["net"], annual["ocf"]
        else:
            sources = self.price_info.get("_field_provenance", {})
            dates = {
                sources.get(field, {}).get("observed_at")
                for field in ("netIncomeToCommon", "operatingCashflow")
            }
            if len(dates) != 1:
                return None
            income = _safe_get(self.price_info, "netIncomeToCommon")
            cash = _safe_get(self.price_info, "operatingCashflow")
        if income is None or income <= 0 or cash is None:
            return None
        return cash / income

    def _score_quality(self) -> float:
        f_score = self._calc_piotroski_f_score()
        if f_score is not None:
            return f_score / 9 * 100
        conversion = self._cash_conversion()
        return _clamp(conversion * 75) if conversion is not None else 0.0

    def _score_momentum(self) -> float:
        score = 50.0
        df_3m = self.price_data.get("3m", {}).get("df")
        df_6m = self.price_data.get("6m", {}).get("df")

        def close_series(frame):
            return frame["close"] if "close" in frame else frame["Close"]

        if df_3m is not None and not df_3m.empty:
            p0 = float(close_series(df_3m).iloc[0])
            p1 = float(close_series(df_3m).iloc[-1])
            ret_3m = (p1 - p0) / p0 * 100 if p0 > 0 else 0
            score += _clamp(ret_3m * 1.0, -20, 20)
        if df_6m is not None and not df_6m.empty:
            p0 = float(close_series(df_6m).iloc[0])
            p1 = float(close_series(df_6m).iloc[-1])
            ret_6m = (p1 - p0) / p0 * 100 if p0 > 0 else 0
            score += _clamp(ret_6m * 0.6, -15, 15)
        return _clamp(score, 0, 100)

    def _score_stability(self) -> float:
        """穩定性評分：波動率 + 負債比。"""
        score = 70.0
        vol = self._estimate_volatility()
        if vol is not None and vol > 0.5:
            score -= 25
        elif vol is not None and vol > 0.35:
            score -= 12
        elif vol is not None and vol > 0.25:
            score -= 5
        elif vol is not None and vol < 0.15:
            score += 10
        elif vol is not None:
            score += 3

        dte = _safe_get(self.price_info, "debtToEquity")
        if dte is not None:
            if dte < 0:
                score -= 18
            elif dte > 100:
                score -= 18
            elif dte > 50:
                score -= 8
            elif dte < 10:
                score += 10

        return _clamp(score, 0, 100)

    def _score_cashflow(self) -> float:
        """現金流評分：FCF 收益率、營運現金流品質。"""
        score = 50.0

        fcf = _safe_get(self.price_info, "freeCashflow")
        if fcf is not None:
            # FCF > 0 是基本門檻
            if fcf > 0:
                score += 20
                # FCF 收益率（FCF / 市值）
                mcap = _safe_get(self.price_info, "marketCap")
                if mcap and mcap > 0:
                    fcf_yield = fcf / mcap
                    score += _clamp(fcf_yield * 1000, 0, 15)
            else:
                score -= 15

        ocf = _safe_get(self.price_info, "operatingCashflow")
        if ocf is not None:
            score += 5 if ocf > 0 else -10

        # 現金 vs 負債
        cash = _safe_get(self.price_info, "totalCash")
        debt = _safe_get(self.price_info, "totalDebt")
        if cash is not None and debt is not None and debt > 0:
            ratio = cash / debt
            if ratio > 1.5:
                score += 10
            elif ratio > 0.5:
                score += 5
            elif ratio < 0.2:
                score -= 10

        return _clamp(score, 0, 100)

    # ═════════════════════════════════════════════════════════
    # 模組 5b：Piotroski F-Score（9 因子評分）
    # ═════════════════════════════════════════════════════════
    #
    def _calc_piotroski_details(self) -> Dict[str, Any]:
        return self._quality

    def _calc_piotroski_f_score(self) -> Optional[int]:
        return self._calc_piotroski_details()["score"]

    # ═════════════════════════════════════════════════════════
    # 模組 5c：Altman Z-Score（破產風險預測）
    # ═════════════════════════════════════════════════════════
    #
    # Altman Z-Score (1968) 公式：
    #   Z = 1.2A + 1.4B + 3.3C + 0.6D + 1.0E
    #   A = 營運資金 / 總資產
    #   B = 保留盈餘 / 總資產
    #   C = 息前稅前淨利 / 總資產
    #   D = 市值 / 總負債
    #   E = 營收 / 總資產
    #
    #   Z > 2.99  → 安全
    #   1.81 < Z < 2.99 → 灰色地帶
    #   Z < 1.81  → 高度破產風險
    #
    #  Taiwan 市場可考慮使用 Emerging Market Z-Score 調整：
    #   Z > 2.5 → 安全, Z < 1.1 → 危險
    # ─────────────────────────────────────────────────────────

    @property
    def _is_financial(self) -> bool:
        if self.stock_info.get("report_type") in {"basi", "bd", "ins", "fh"}:
            return True
        sector = _safe_get(self.stock_info, "sector", "") or _safe_get(
            self.price_info, "sector", ""
        )
        industry = _safe_get(self.stock_info, "industry", "") or _safe_get(
            self.price_info, "industry", ""
        )
        value = f"{sector} {industry}".lower()
        keywords = (
            "financial",
            "bank",
            "insurance",
            "asset management",
            "investment",
            "金融",
            "銀行",
            "保險",
            "證券",
            "金控",
            "投信",
        )
        return any(keyword in value for keyword in keywords)

    def _calc_altman_z_score(self) -> Optional[float]:
        """Original public-manufacturer Altman model; incomplete inputs are unavailable."""
        if self._is_financial or self.is_etf:
            return None
        current = self.annual.get("latest", {})
        pi = {
            "totalAssets": current.get("assets"),
            "currentAssets": current.get("current_assets"),
            "currentLiabilities": current.get("current_liabilities"),
            "retainedEarnings": current.get("retained"),
            "ebit": current.get("ebit"),
            "marketCap": _number(self.price_info.get("marketCap")),
            "totalLiabilities": current.get("liabilities"),
            "totalRevenue": current.get("sales"),
        }
        values = pi
        if any(value is None for value in values.values()):
            return None
        if min(values["totalAssets"], values["totalLiabilities"], values["marketCap"]) <= 0:
            return None

        assets = values["totalAssets"]
        a_ratio = (values["currentAssets"] - values["currentLiabilities"]) / assets
        b_ratio = values["retainedEarnings"] / assets
        c_ratio = values["ebit"] / assets
        d_ratio = values["marketCap"] / values["totalLiabilities"]
        e_ratio = values["totalRevenue"] / assets
        score = 1.2 * a_ratio + 1.4 * b_ratio + 3.3 * c_ratio + 0.6 * d_ratio + e_ratio
        return round(score, 3)

    @staticmethod
    def _altman_status(score: Optional[float]) -> str:
        if score is None:
            return "unavailable"
        if score < 1.81:
            return "distress"
        if score <= 2.99:
            return "grey"
        return "safe"

    # ═════════════════════════════════════════════════════════
    # 模組 5d：Graham Number（葛拉漢數字）
    # ═════════════════════════════════════════════════════════
    #
    # Graham Number = √(22.5 × EPS × BVPS)
    #   22.5 = 15(PE上限) × 1.5(PB上限)
    #   僅保留為固定倍數的歷史試算
    # ─────────────────────────────────────────────────────────

    def _calc_graham_number(self) -> Optional[float]:
        """計算 Graham Number 固定倍數情境。"""
        eps = self.ttm_eps
        bvps = _number(self.price_info.get("bookValue"))
        if eps and bvps and eps > 0 and bvps > 0:
            return round((22.5 * eps * bvps) ** 0.5, 2)
        return None

    # ═════════════════════════════════════════════════════════
    def calculate_overall_rating(self) -> Dict[str, Any]:
        """Legacy callers receive no composite grade across overlapping scores."""
        return {"rating": "N/A", "score": None, "coverage": 0.0, "status": "retired"}

    def get_risk_warnings(self) -> List[Dict[str, Any]]:
        """產生風險預警信號。

        回傳列表，每項含 type / level (red/yellow/green) / msg / horizon (short/mid/long)。
        """
        fair = self.get_fair_price_range()
        rev = self.assess_revenue_growth()
        health = self.calculate_health_score()
        f_score = self._calc_piotroski_f_score()
        z_score = self._calc_altman_z_score()
        warnings = []

        # ── 營收衰退 ──
        if rev:
            if rev.get("consecutive_negative_months", 0) >= 3:
                warnings.append(
                    {
                        "type": "營收衰退",
                        "level": "red",
                        "horizon": "mid",
                        "msg": f"連續 {rev['consecutive_negative_months']} 個月營收年增率為負",
                    }
                )
            elif rev.get("consecutive_negative_months", 0) >= 1:
                warnings.append(
                    {
                        "type": "營收衰退",
                        "level": "yellow",
                        "horizon": "mid",
                        "msg": "近月營收年增率出現負值",
                    }
                )
            if rev.get("decelerating"):
                warnings.append(
                    {
                        "type": "成長放緩",
                        "level": "yellow",
                        "horizon": "mid",
                        "msg": "營收年增率動能減弱",
                    }
                )

        # ── 估值風險 ──
        if fair and fair.get("current_pe") and fair.get("pe_p75"):
            if fair["current_pe"] > fair["pe_p75"] * 1.2:
                warnings.append(
                    {
                        "type": "高估值",
                        "level": "red",
                        "horizon": "mid",
                        "msg": f"本益比 {fair['current_pe']} 顯著高於歷史 75% 分位 {fair['pe_p75']}",
                    }
                )
            elif fair["current_pe"] > fair["pe_p75"]:
                warnings.append(
                    {
                        "type": "高估值",
                        "level": "yellow",
                        "horizon": "mid",
                        "msg": f"本益比 {fair['current_pe']} 高於歷史 75% 分位 {fair['pe_p75']}",
                    }
                )

        if (fair or {}).get("earnings_check", {}) and fair["earnings_check"]["flags"]:
            warnings.append({
                "type": "獲利波動", "level": "yellow", "horizon": "mid",
                "msg": "獲利集中或跨年差異大，請核對財報附註與估值計分依據。",
            })
        elif fair and fair.get("current_pe") and fair.get("pe_p25"):
            if fair["current_pe"] < fair["pe_p25"] * 0.8:
                warnings.append(
                    {
                        "type": "估值偏低",
                        "level": "green",
                        "horizon": "mid",
                        "msg": "本益比顯著低於歷史區間，注意是否有基本面疑慮",
                    }
                )

        # ── 波動風險 ──
        vol = self._estimate_volatility()
        if vol is not None and vol > 0.5:
            warnings.append(
                {
                    "type": "波動過大",
                    "level": "red",
                    "horizon": "short",
                    "msg": f"年化波動率 {vol * 100:.0f}%，短線風險偏高",
                }
            )
        elif vol is not None and vol > 0.35:
            warnings.append(
                {
                    "type": "波動較大",
                    "level": "yellow",
                    "horizon": "short",
                    "msg": f"年化波動率 {vol * 100:.0f}%",
                }
            )

        # ── EPS 衰退 ──
        eps_growth = self._eps_growth_rate
        if eps_growth is not None and eps_growth < -0.1:
            warnings.append(
                {
                    "type": "EPS 下滑",
                    "level": "red",
                    "horizon": "mid",
                    "msg": f"近四季 EPS 較前四季衰退 {abs(eps_growth) * 100:.0f}%",
                }
            )

        # ── Piotroski 低分（品質風險）──
        if f_score is not None and f_score <= 2:
            warnings.append(
                {
                    "type": "財務品質",
                    "level": "red",
                    "horizon": "long",
                    "msg": f"Piotroski F-Score 僅 {f_score}/9，財務體質需警惕",
                }
            )
        elif f_score is not None and f_score <= 3:
            warnings.append(
                {
                    "type": "財務品質",
                    "level": "yellow",
                    "horizon": "long",
                    "msg": f"Piotroski F-Score 僅 {f_score}/9，財務基本面偏弱",
                }
            )

        # ── Altman Z-Score（破產風險）──
        if z_score is not None:
            if z_score < 1.81:
                warnings.append(
                    {
                        "type": "財務壓力",
                        "level": "red",
                        "horizon": "long",
                        "msg": f"Altman Z-Score {z_score}，財務結構需警惕",
                    }
                )
            elif z_score <= 2.99:
                warnings.append(
                    {
                        "type": "財務壓力",
                        "level": "yellow",
                        "horizon": "long",
                        "msg": f"Altman Z-Score {z_score}，財務結構處於灰色地帶",
                    }
                )

        # ── 流動性風險 ──
        cash = _safe_get(self.price_info, "totalCash")
        debt = _safe_get(self.price_info, "totalDebt")
        if cash is not None and debt is not None and debt > 0:
            if cash / debt < 0.2:
                warnings.append(
                    {
                        "type": "流動性",
                        "level": "yellow",
                        "horizon": "long",
                        "msg": "現金/負債比率偏低，留意流動性風險",
                    }
                )

        # ── 獲利能力衰退 ──
        roa = self.annual.get("latest", {}).get("roa")
        roa_prev = self.annual.get("previous", {}).get("roa")
        if roa is not None and roa_prev is not None:
            if roa < roa_prev * 0.7 and roa_prev > 0:
                warnings.append(
                    {
                        "type": "獲利衰退",
                        "level": "yellow",
                        "horizon": "mid",
                        "msg": "ROA 較去年同期顯著下滑",
                    }
                )

        # ── 健康度總評警示 ──
        if health["total_score"] is not None and health["total_score"] < 45:
            warnings.append(
                {
                    "type": "綜合健康度",
                    "level": "red",
                    "horizon": "mid",
                    "msg": f"綜合健康度僅 {health['total_score']} 分，整體表現偏弱",
                }
            )

        return warnings

    # ═══════════════════════════════════════════
    # 模組 7：白話分析文字
    # ═══════════════════════════════════════════

    def generate_analysis_text(self) -> str:
        fair = self.get_fair_price_range()
        score = self.calculate_health_score()
        warnings = self.get_risk_warnings()
        peg = self.get_peg()
        rev = self.assess_revenue_growth()
        graham = self._calc_graham_number()
        f_score = self._calc_piotroski_f_score()

        lines = []
        name = self.stock_info.get("name", self.stock_id)

        # 整體評級
        lines.append(f"【{name} 估值分析】")
        if score.get("total_score") is None:
            lines.append(
                f"健康評分：資料不足（覆蓋率 {score.get('coverage', 0) * 100:.0f}%）"
            )
        else:
            lines.append(f"健康評分：{score['total_score']} 分（{score['level']}）")

        # 新指標摘要
        if f_score is not None:
            lines.append(f"Piotroski F-Score：{f_score}/9")
        if graham:
            lines.append(f"Graham Number（固定倍數參考）為 {graham} 元。")

        # 價格區間
        if fair and fair.get("cheap") and fair.get("current_price"):
            cp = fair.get("current_price", 0)
            cheap = fair["cheap"]
            fair_p = fair["fair"]
            exp = fair["expensive"]
            if cp <= cheap:
                zone = "位於 P25 或以下"
            elif cp <= fair_p:
                zone = "介於 P25 與 P50 之間"
            elif cp <= exp:
                zone = "介於 P50 與 P75 之間"
            else:
                zone = "高於 P75"
            lines.append(
                f"歷史估值情境（P25、P50、P75）為 {cheap:.2f}、{fair_p:.2f}、{exp:.2f} 元。"
            )
            lines.append(f"目前股價 {cp:.2f} 元，{zone}。")

        # PE 分析
        if ((fair or {}).get("earnings_check") or {}).get("flags"):
            lines.append(score["components"]["valuation"]["note"])
        elif fair and fair.get("current_pe") and fair.get("pe_p50"):
            cur_pe = fair["current_pe"]
            med_pe = fair["pe_p50"]
            if cur_pe < med_pe * 0.9:
                lines.append(f"本益比 {cur_pe} 低於歷史中位數 {med_pe}。")
            elif cur_pe > med_pe * 1.1:
                lines.append(f"本益比 {cur_pe} 高於歷史中位數 {med_pe}，估值相對較高。")
            else:
                lines.append(f"本益比 {cur_pe} 與歷史中位數 {med_pe} 相當。")

        # PEG
        if peg and peg.get("peg") is not None:
            p = peg["peg"]
            lines.append(f"歷史 PEG 為 {p}，成長率取自過去八季，不代表未來增速。")

        # 營收趨勢
        if rev and rev.get("avg_recent_yoy_pct") is not None:
            yoy = rev["avg_recent_yoy_pct"]
            if yoy > 20:
                lines.append(f"近期營收年增率平均 {yoy}%，成長動能強勁。")
            elif yoy > 5:
                lines.append(f"近期營收年增率平均 {yoy}%，穩定成長。")
            elif yoy > -5:
                lines.append(f"近期營收年增率約 {yoy}%，營收大致持平。")
            else:
                lines.append(f"近期營收年增率 {yoy}%，營收衰退需注意。")
            if rev.get("accelerating"):
                lines.append("營收動能正在增強，趨勢正向。")
            elif rev.get("decelerating"):
                lines.append("營收動能放緩，需關注是否為短期現象。")
            if rev.get("consecutive_positive_months", 0) >= 6:
                lines.append(
                    f"連續 {rev['consecutive_positive_months']} 個月營收正成長，表現穩定。"
                )

        # 安全邊際
        mos = self.get_margin_of_safety()
        if mos:
            pct = mos.get("margin_of_safety_pct")
            if pct is not None and pct > 0:
                lines.append(f"目前價格較歷史中位數情境低 {pct}%。")
            elif pct is not None and pct < 0:
                lines.append(f"目前價格較歷史中位數情境高 {abs(pct)}%。")

        # 風險摘要
        red = [w for w in warnings if w["level"] == "red"]
        yellow = [w for w in warnings if w["level"] == "yellow"]
        if red:
            lines.append(
                f"風險提醒：發現 {len(red)} 項紅燈警訊（{', '.join(w['type'] for w in red)}），請審慎評估。"
            )
        if yellow:
            lines.append(
                f"注意：{len(yellow)} 項黃燈觀察（{', '.join(w['type'] for w in yellow)}）。"
            )

        return "\n".join(lines)

    # ── ETF 評分 ──

    def _calculate_etf_health_score(self) -> Dict[str, Any]:
        """Expose the same structure screen to legacy callers without rewarding yield."""
        from models.safety_model import assess_etf_structure

        screen = assess_etf_structure({
            "total_assets": self.price_info.get("totalAssets"),
            "avg_volume": self.price_info.get("averageVolume"),
            "expense_ratio": self.price_info.get("annualReportExpenseRatio"),
            "tracking_index": self.stock_info.get("tracking_index"),
            "premium_pct": self.price_info.get("_matched_premium_pct"),
        })
        return {
            "total_score": screen.get("score"),
            "coverage": screen["coverage"],
            "components": screen["components"],
            "level": screen.get("experimental_rating"),
        }

    def _calculate_etf_risk_warnings(self) -> List[Dict[str, Any]]:
        """ETF 專屬風險預警。"""
        pi = self.price_info
        warnings = []

        er = _safe_get(pi, "annualReportExpenseRatio")
        if er is not None and er > 0.01:
            warnings.append(
                {
                    "type": "費用率偏高",
                    "level": "yellow",
                    "horizon": "long",
                    "msg": f"費用率 {(er * 100):.2f}% > 1%，長期持有成本偏高",
                }
            )

        premium = _number(pi.get("_matched_premium_pct"))
        if premium is not None:
            if premium > 2:
                warnings.append(
                    {
                        "type": "溢價過大",
                        "level": "yellow",
                        "horizon": "short",
                        "msg": f"溢價 {premium:.2f}%，請核對市價與淨值的時間",
                    }
                )
            elif premium < -2:
                warnings.append(
                    {
                        "type": "折價過大",
                        "level": "yellow",
                        "horizon": "short",
                        "msg": f"折價 {abs(premium):.2f}%，請核對市價與淨值的時間",
                    }
                )

        aum = _safe_get(pi, "totalAssets")
        if aum is not None and aum < 5e9:
            warnings.append(
                {
                    "type": "規模偏小",
                    "level": "yellow",
                    "horizon": "long",
                    "msg": "基金規模偏小，留意清算風險",
                }
            )

        avg_vol = _safe_get(pi, "averageVolume")
        if avg_vol is not None and avg_vol < 100e3:
            warnings.append(
                {
                    "type": "流動性低",
                    "level": "yellow",
                    "horizon": "short",
                    "msg": "日均成交量偏低，買賣價差可能較大",
                }
            )

        return warnings

    def _generate_etf_analysis_text(self) -> str:
        """ETF 白話分析文字。"""
        pi = self.price_info
        name = self.stock_info.get("name", self.stock_id)
        parts = [f"【{name} ETF 分析】"]
        if not any(pi.get(k) for k in ("navPrice", "totalAssets", "averageVolume")):
            parts.append("ETF 結構資料不足")

        er = _safe_get(pi, "annualReportExpenseRatio")
        if er is not None:
            parts.append(
                f"費用率 {(er * 100):.2f}% — {'偏低' if er <= 0.005 else '合理' if er <= 0.01 else '偏高'}"
            )

        premium = _number(pi.get("_matched_premium_pct"))
        if premium is not None:
            parts.append(
                f"市價相對淨值差異 {premium:+.2f}%（請核對資料時間）"
            )

        aum = _safe_get(pi, "totalAssets")
        if aum is not None:
            aum_str = f"{aum / 1e8:,.0f} 億元"
            parts.append(f"基金規模 {aum_str}")

        div_yield = _safe_get(pi, "yield")
        if div_yield is not None:
            parts.append(f"殖利率 {(div_yield * 100):.2f}%")

        parts.append("ETF 不適用個股 PE 估值，請以折溢價與費用率為主要評估依據。")
        return "。".join(parts)

    # ═══════════════════════════════════════════
    # 彙總輸出
    # ═══════════════════════════════════════════

    def full_analysis(self) -> Dict[str, Any]:
        """完整分析輸出，保持與舊版相容並加入新欄位。"""
        if self.is_etf:
            return {
                "is_etf": True,
                "fair_price_range": {"current_price": self.current_price}
                if self.current_price
                else None,
                "margin_of_safety": None,
                "peg": None,
                "revenue_growth": self.assess_revenue_growth(),
                "health_score": None,
                "overall_rating": None,
                "quality_score": None,
                "altman_z_score": None,
                "graham_number": None,
                "piotroski_f_score": None,
                "risk_warnings": self._calculate_etf_risk_warnings(),
                "analysis_text": self._generate_etf_analysis_text(),
            }
        return {
            "valuation_status": self._valuation_status(),
            "fair_price_range": self.get_fair_price_range(),
            "margin_of_safety": self.get_margin_of_safety(),
            "peg": self.get_peg(),
            "revenue_growth": self.assess_revenue_growth(),
            "health_score": self.calculate_health_score(),
            "overall_rating": None,
            "quality_score": {
                "piotroski_f_score": self._calc_piotroski_f_score(),
                "piotroski_details": self._calc_piotroski_details(),
                "altman_z_score": self._calc_altman_z_score(),
                "altman_status": self._altman_status(self._calc_altman_z_score()),
                "annual_period": self.annual.get("latest", {}).get("period"),
                "cash_period": self.annual["latest"]["period"]
                if self.annual and self.annual["latest"]["ocf"] is not None else None,
                "cash_conversion": self._cash_conversion(),
                "altman_model": "original_public_manufacturer",
                "graham_number": self._calc_graham_number(),
            },
            "risk_warnings": self.get_risk_warnings(),
            "analysis_text": self.generate_analysis_text(),
        }
