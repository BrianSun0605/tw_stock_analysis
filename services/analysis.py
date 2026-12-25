import base64
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

import stock.normalizer as stock_normalizer
from news.aggregator import NewsAggregator
from models.growth_model import assess_revenue_growth, unavailable as growth_unavailable
from models.safety_model import assess_company_safety, assess_etf_structure
from report.generator import PDFReport
from stock.calendar import get_calendar_events
from stock.data import (
    _plot_eps_chart,
    _plot_price_chart,
    _plot_revenue_chart,
    get_basic_stock_info,
    get_eps_data,
    get_price_data,
    get_revenue_data,
)
from stock.dividend import get_dividend_data
from stock.etf_nav import resolve_nav
from stock.peers import get_peers_comparison
from stock.official_financials import (
    OfficialSourceError,
    get_official_financials,
)
from stock.yf_errors import YFINANCE_EXCEPTIONS
from services.market_snapshot import MarketDataSnapshot
from valuation.analyzer import ValuationAnalyzer
from config import TASK_ARTIFACT_DIR


class AnalysisError(RuntimeError):
    """A user-facing analysis failure with no internal traceback disclosure."""


class AnalysisCancelled(AnalysisError):
    """The user cancelled the task or its deadline elapsed."""


SUPPORTED_ANALYSIS_ASSET_TYPES = {"stock", "tdr", "etf"}
ASSET_TYPE_NAMES = {
    "etn": "ETN",
    "reit": "REIT",
    "preferred_stock": "特別股",
}


def _checkpoint(cancel_event=None, deadline: Optional[float] = None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AnalysisCancelled("工作已由使用者取消。")
    if deadline is not None and time.time() > deadline:
        raise AnalysisCancelled("工作超過允許時間，已停止以避免持續佔用資源。")


@dataclass
class AnalysisResult:
    stock_info: Dict[str, Any]
    preview: Dict[str, Any]
    output_path: Optional[str]
    valuation: Dict[str, Any]
    report_context: Dict[str, Any]
    chart_language: str = "zh-TW"


def _image_data_url(path: Optional[str]) -> Optional[str]:
    if not path or not os.path.isfile(path):
        return None
    extension = os.path.splitext(path)[1].lower()
    mime = "image/jpeg" if extension in (".jpg", ".jpeg") else "image/png"
    with open(path, "rb") as handle:
        return f"data:{mime};base64," + base64.b64encode(handle.read()).decode("ascii")


def _resolve_stock(query: str) -> Dict[str, Any]:
    stock_info = stock_normalizer.normalize(query)
    if stock_info.get("stock_id"):
        return stock_info
    results = stock_normalizer.search_stock(query)
    if not results:
        raise AnalysisError(f"查不到「{query}」相關的上市櫃股票。")
    return results[0]


def _ensure_supported_analysis_type(stock_info: Dict[str, Any]) -> None:
    asset_type = str(stock_info.get("asset_type") or "")
    if asset_type and asset_type not in SUPPORTED_ANALYSIS_ASSET_TYPES:
        product_name = ASSET_TYPE_NAMES.get(asset_type, asset_type)
        raise AnalysisError(
            f"{product_name} 已納入官方搜尋主檔，但專用分析模型尚未完成；"
            "為避免套用錯誤公式，目前不產生評級或 PDF。"
        )


def _price_date(price_data: Dict[str, Any]) -> Optional[str]:
    for period in ("1y", "6m", "3m"):
        frame = price_data.get(period, {}).get("df")
        if frame is not None and not frame.empty:
            return str(frame.index[-1].date())
    return None


def _build_preview(
    basic_info,
    stock_info,
    price_data,
    price_info,
    revenue_data,
    revenue_chart,
    eps_data,
    eps_chart,
    news_data,
    valuation,
    dividend_data,
    calendar_events,
    peers_data,
    model_assessments=None,
    financial_snapshot=None,
    snapshot_created_at=None,
):
    fair = valuation.get("fair_price_range") or {}
    health = valuation.get("health_score") or {}
    peg = valuation.get("peg") or {}
    quality = valuation.get("quality_score") or {}
    model_assessments = model_assessments or {}
    financial_provenance = dict(price_info.get("_field_provenance", {}))
    units = {
        "grossMargins": "ratio",
        "operatingMargins": "ratio",
        "profitMargins": "ratio",
        "returnOnEquity": "ratio",
        "returnOnAssets": "ratio",
        "debtToEquity": "percent",
        "freeCashflow": "TWD",
        "totalCash": "TWD",
        "totalDebt": "TWD",
        "revenueGrowth": "ratio",
        "earningsGrowth": "ratio",
        "revenuePerShare": "TWD_per_share",
        "bookValue": "TWD_per_share",
        "dividendYield": "ratio",
        "payoutRatio": "ratio",
        "beta": "ratio",
        "fiftyTwoWeekHigh": "TWD",
        "fiftyTwoWeekLow": "TWD",
        "fiftyDayAverage": "TWD",
        "twoHundredDayAverage": "TWD",
    }
    for field, unit in units.items():
        if field in financial_provenance or basic_info.get(field) is None:
            continue
        financial_provenance[field] = {
            "value": basic_info[field],
            "source": "Yahoo Finance info",
            "observed_at": _price_date(price_data) or "",
            "fetched_at": snapshot_created_at or "",
            "unit": unit,
            "currency": "TWD" if unit.startswith("TWD") else None,
            "status": "fallback",
            "note": "Yahoo 未提供此欄位的獨立觀測日期；日期以本次分析快照標示。",
        }
    # Keep the original retrieval times, including on cached dividends and peers.
    # The price of the selected company is documented separately from Yahoo info.
    references = []
    if dividend_data.get("has_dividend"):
        references.append(("dividend", "", dividend_data))
    if calendar_events.get("ex_dividend") or calendar_events.get("earnings"):
        references.append(("calendar", "", calendar_events))
    for peer in peers_data or []:
        references.append(("peer", peer.get("stock_id", ""), peer))
    supplemental = [
        {
            "kind": kind,
            "ticker": ticker,
            "source": record.get("source"),
            "fetched_at": record.get("fetched_at"),
            "observed_at": record.get("observed_at"),
            "status": "fallback" if record.get("source") else "unavailable",
        }
        for kind, ticker, record in references
    ]
    preview = {
        "is_etf": bool(valuation.get("is_etf")),
        "stock": {
            "name": basic_info.get("name") or stock_info.get("name"),
            "name_en": basic_info.get("name_en"),
            "stock_id": stock_info["stock_id"],
            "industry": basic_info.get("industry") or stock_info.get("industry", ""),
            "sector": basic_info.get("sector", ""),
            "market": stock_info.get("market", ""),
            "asset_type": stock_info.get("asset_type", ""),
            "tracking_index": basic_info.get("tracking_index")
            or stock_info.get("tracking_index", ""),
            "current_price": basic_info.get("current_price"),
            "day_change_pct": basic_info.get("day_change_pct"),
            "market_cap": basic_info.get("market_cap"),
            "pe": price_info.get("trailingPE"),
            "price_date": _price_date(price_data),
            "description": basic_info.get("description", ""),
            "country": basic_info.get("country", ""),
            "website": basic_info.get("website", ""),
            "employees": basic_info.get("employees"),
        },
        "financials": {
            field: basic_info[field]
            for field in (
                "grossMargins",
                "operatingMargins",
                "profitMargins",
                "returnOnEquity",
                "returnOnAssets",
                "debtToEquity",
                "freeCashflow",
                "totalCash",
                "totalDebt",
                "revenueGrowth",
                "earningsGrowth",
                "revenuePerShare",
                "bookValue",
                "dividendYield",
                "payoutRatio",
                "beta",
                "fiftyTwoWeekHigh",
                "fiftyTwoWeekLow",
                "fiftyDayAverage",
                "twoHundredDayAverage",
            )
            if basic_info.get(field) is not None
        },
        "fair_price": {
            "cheap": fair.get("cheap"),
            "fair": fair.get("fair"),
            "expensive": fair.get("expensive"),
            "current": fair.get("current_price"),
            "current_pe": fair.get("current_pe"),
            "eps_growth_decimal": fair.get("eps_growth_rate"),
            "eps_growth_pct": (
                round(fair["eps_growth_rate"] * 100, 2)
                if fair.get("eps_growth_rate") is not None
                else None
            ),
            "sample_size": fair.get("sample_size"),
            "ttm_eps": fair.get("ttm_eps"),
            "ttm_source": fair.get("ttm_source"),
            "pe_p25": fair.get("pe_p25"),
            "pe_p50": fair.get("pe_p50"),
            "pe_p75": fair.get("pe_p75"),
            "largest_quarter_pct": fair.get("largest_quarter_pct"),
            "earnings_check": fair.get("earnings_check"),
            "two_year_eps": fair.get("two_year_eps"),
            "two_year_price": fair.get("two_year_price"),
        }
        if fair
        else None,
        "health_score": {
            "coverage": health.get("coverage"),
            "components": health.get("components", {}),
        }
        if health
        else None,
        "model_assessments": model_assessments,
        "peg": {
            "peg": peg.get("peg"),
            "verdict": peg.get("verdict"),
            "eps_growth_decimal": peg.get("eps_growth_decimal"),
            "eps_growth_pct": peg.get("eps_growth_pct"),
        }
        if peg
        else None,
        "quality_score": quality or None,
        "risk_warnings": valuation.get("risk_warnings", []),
        "dividend": {
            "yield": dividend_data.get("latest_yield"),
            "yield_basis": dividend_data.get("latest_yield_basis"),
            "last_completed_year": dividend_data.get("last_completed_year"),
            "ytd_yield": dividend_data.get("ytd_yield"),
            "consecutive_years": dividend_data.get("consecutive_years"),
        }
        if dividend_data.get("has_dividend")
        else None,
        "revenue": {
            "latest_yoy": revenue_data[-1].get("yoy"),
            "month": revenue_data[-1].get("month"),
            "year": revenue_data[-1].get("year"),
        }
        if revenue_data
        else None,
        "eps": {
            "eps": eps_data[-1].get("eps"),
            "year": eps_data[-1].get("year"),
            "quarter": eps_data[-1].get("quarter"),
        }
        if eps_data
        else None,
        "etf_data": {
            "nav_price": basic_info.get("nav_price"),
            "expense_ratio": basic_info.get("expense_ratio"),
            "total_assets": basic_info.get("total_assets"),
            "etf_category": basic_info.get("etf_category"),
            "fund_family": basic_info.get("fund_family"),
            "avg_volume": basic_info.get("avg_volume"),
            "etf_yield": basic_info.get("etf_yield"),
            "premium_pct": basic_info.get("premium_pct"),
            "nav_date": basic_info.get("nav_date"),
            "nav_source": basic_info.get("nav_source"),
            "nav_status": basic_info.get("nav_status"),
            "nav_close": basic_info.get("nav_close"),
        }
        if basic_info.get("is_etf")
        else None,
        "peers": peers_data,
        "calendar": calendar_events,
        "news": [
            {
                "title": item.title,
                "source": item.source,
                "date": item.publish_date,
                "summary": item.summary,
                "sentiment": item.sentiment,
                "sentiment_reason": getattr(item, "sentiment_reason", ""),
                "sentiment_evidence": getattr(item, "sentiment_evidence", ""),
                "url": item.url,
                "matched_keyword": item.matched_keyword,
                "is_fallback": item.is_fallback,
            }
            for item in news_data.get("items", [])[:10]
        ],
        "news_sentiment": news_data.get("sentiment", {}),
        "sentiment_method": news_data.get("sentiment_method"),
        "provider_status": news_data.get("provider_status", {}),
        "chart_revenue": _image_data_url(revenue_chart),
        "chart_eps": _image_data_url(eps_chart),
        "chart_price": None,
        "charts_price": {},
        "data_quality": {
            "stock_mapping_source": stock_normalizer.STOCK_DB_SOURCE,
            "stock_mapping_status": stock_normalizer.STOCK_DB_STATUS,
            "stock_mapping_updated_at": stock_normalizer.STOCK_DB_UPDATED_AT,
            "health_coverage": health.get("coverage"),
            "valuation_status": valuation.get("valuation_status"),
            "price_stale": bool(price_info.get("_price_stale")),
            "revised_closes": price_info.get("_revised_closes", []),
            "revisions": [
                {
                    "series": series,
                    "period": row.get("observed_at") or row.get("label"),
                    **row["revision"],
                }
                for series, rows in (("eps", eps_data), ("revenue", revenue_data))
                for row in rows
                if row.get("revision")
            ],
            "eps_conflicts": [
                {
                    "period": row.get("label"),
                    "selected": row["eps"],
                    "alternative": row["eps_conflict"],
                }
                for row in eps_data
                if "eps_conflict" in row
            ],
            "piotroski_coverage": (quality.get("piotroski_details") or {}).get(
                "coverage"
            ),
            "eps_source": eps_data[-1].get("source") if eps_data else None,
            "revenue_source": revenue_data[-1].get("source") if revenue_data else None,
            "official_financial_status": (financial_snapshot or {}).get("status"),
            "official_financial_note": (financial_snapshot or {}).get("note"),
        },
        "data_provenance": {
            "supplemental": supplemental,
            "current_price": {
                "value": basic_info.get("current_price"),
                "source": price_info.get("_price_source", "Yahoo Finance"),
                "observed_at": _price_date(price_data) or "",
                "fetched_at": price_info.get("_price_fetched_at")
                or snapshot_created_at
                or "",
                "unit": "TWD",
                "currency": "TWD",
                "status": "stale" if price_info.get("_price_stale") else "fallback",
                "note": "舊收盤價，已停用估值。"
                if price_info.get("_price_stale")
                else "Yahoo 行情無法使用，採 FinMind 日收盤價。"
                if price_info.get("_price_source")
                else "目前即時／歷史價格來源為 Yahoo Finance。",
            },
            "latest_revenue": revenue_data[-1].get("data_value")
            if revenue_data
            else None,
            "latest_eps": eps_data[-1].get("data_value") if eps_data else None,
            "financial_fields": financial_provenance,
            "official_cumulative_eps": (financial_snapshot or {}).get(
                "official_cumulative_eps"
            ),
        },
    }
    for period in ("1y", "6m", "3m"):
        chart = price_data.get(period, {}).get("chart")
        if chart and preview["chart_price"] is None:
            preview["chart_price"] = _image_data_url(chart)
        variants = price_data.get(period, {}).get("charts", {})
        if variants:
            preview["charts_price"] = {
                name: _image_data_url(path) for name, path in variants.items()
            }
            break
    return preview


def analyze(
    query: str,
    *,
    generate_report: bool = True,
    artifact_id: Optional[str] = None,
    include_news: bool = True,
    progress: Optional[Callable[[str], None]] = None,
    preview_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    report_progress: Optional[Callable[[int, int, str], None]] = None,
    cancel_event=None,
    deadline: Optional[float] = None,
    language: str = "zh-TW",
) -> AnalysisResult:
    emit = progress or (lambda _message: None)
    _checkpoint(cancel_event, deadline)
    stock_info = _resolve_stock(query)
    _ensure_supported_analysis_type(stock_info)
    stock_id = stock_info["stock_id"]
    market = stock_info.get("market", "")
    emit(f"開始分析：{stock_info.get('name', stock_id)} ({stock_id})")
    if not artifact_id or not re.fullmatch(r"[a-f0-9]{32}", artifact_id):
        artifact_id = uuid.uuid4().hex
    artifact_dir = os.path.join(TASK_ARTIFACT_DIR, artifact_id, "charts")
    os.makedirs(artifact_dir, exist_ok=True)
    snapshot = MarketDataSnapshot(stock_id, market)

    emit("[1/5] 取得基本資訊與股價資料")
    _checkpoint(cancel_event, deadline)
    basic_info = get_basic_stock_info(stock_id, stock_info, snapshot=snapshot)
    is_etf = bool(basic_info.get("is_etf"))
    stock_info = {**stock_info, "is_etf": is_etf}
    language = "en" if language == "en" else "zh-TW"
    price_data, price_info = get_price_data(
        stock_id,
        market=market,
        artifact_dir=artifact_dir,
        snapshot=snapshot,
        language=language,
    )
    if not any(
        item.get("df") is not None and not item["df"].empty
        for item in price_data.values()
    ):
        raise AnalysisError("無法取得股價資料，請稍後再試。")
    if price_info.get("_price_source"):
        # A fallback price must use the same date and source as its chart.
        basic_info.pop("current_price", None)
        basic_info.pop("day_change_pct", None)
    if basic_info.get("current_price") is None:
        for period in ("1y", "6m", "3m"):
            frame = price_data.get(period, {}).get("df")
            if frame is not None and not frame.empty and "close" in frame:
                basic_info["current_price"] = float(frame["close"].iloc[-1])
                break
    if basic_info.get("current_price") is not None:
        price_info["currentPrice"] = basic_info["current_price"]
    price_info["price_date"] = _price_date(price_data)
    if is_etf:
        basic_info.update(resolve_nav(stock_id, basic_info, price_info, price_data))
        price_info["_matched_premium_pct"] = basic_info["premium_pct"]
    if price_info.get("_price_stale"):
        emit("行情服務暫時無法更新，使用舊收盤價並停用估值。")
    elif price_info.get("_price_source"):
        emit("Yahoo 歷史行情無法使用，採 FinMind 每日收盤價。")
    if basic_info.get("etf_yield") is not None:
        price_info["yield"] = basic_info["etf_yield"]

    emit("[2/5] 取得營收與 EPS")
    _checkpoint(cancel_event, deadline)
    financial_snapshot = None
    financial_issue = None
    if is_etf:
        revenue_data, revenue_chart = [], None
        eps_data, eps_chart = [], None
    else:
        try:
            financial_snapshot = get_official_financials(stock_id, market, stock_info)
        except OfficialSourceError as exc:
            financial_issue = str(exc)
            emit(f"官方季度財報無法驗證，略過該份財報：{exc}")
        _checkpoint(cancel_event, deadline)
        revenue_data, revenue_chart = get_revenue_data(
            stock_id, market=market, artifact_dir=artifact_dir, language=language
        )
        _checkpoint(cancel_event, deadline)
        eps_data, eps_chart = get_eps_data(
            stock_id,
            market=market,
            artifact_dir=artifact_dir,
            snapshot=snapshot,
            official_financials=financial_snapshot,
            language=language,
        )
        if not eps_data:
            emit("缺少單季 EPS，略過依賴季度序列的估值。")

    emit("[3/5] 取得財報並計算指標")
    _checkpoint(cancel_event, deadline)
    balance_sheet = None
    financials = None
    cashflow = None
    if not is_etf:
        if financial_snapshot:
            stock_info["report_type"] = financial_snapshot.get("report_type")
            fields = financial_snapshot.get("fields", {})
            price_info.update(fields)
            if "bookValue" in fields:
                basic_info["bookValue"] = fields["bookValue"]
            price_info.setdefault("_field_provenance", {}).update(
                financial_snapshot.get("field_values", {})
            )
        try:
            balance_sheet = snapshot.balance_sheet()
        except YFINANCE_EXCEPTIONS:
            emit("Yahoo 年度資產負債表暫時無法取得。")
        try:
            financials = snapshot.financials()
        except YFINANCE_EXCEPTIONS:
            emit("Yahoo 年度損益表暫時無法取得。")
        if (
            getattr(balance_sheet, "empty", True) is False
            and getattr(financials, "empty", True) is False
        ):
            _checkpoint(cancel_event, deadline)
            try:
                cashflow = snapshot.cashflow()
            except YFINANCE_EXCEPTIONS + (AttributeError,):
                emit("年度現金流量表無法取得，略過依賴它的品質指標。")
    analyzer = ValuationAnalyzer(
        stock_id,
        eps_data,
        price_data,
        revenue_data,
        stock_info,
        price_info,
        balance_sheet=balance_sheet,
        financials=financials,
        cashflow=cashflow,
    )
    valuation = analyzer.full_analysis()
    if not is_etf:
        current_pe = (valuation.get("fair_price_range") or {}).get("current_pe")
        price_info["trailingPE"] = current_pe
        basic_info["trailingPE"] = current_pe
        price = basic_info.get("current_price")
        book = basic_info.get("bookValue")
        pb = (
            round(price / book, 4)
            if not price_info.get("_price_stale")
            and price
            and price > 0
            and book
            and book > 0
            else None
        )
        price_info["priceToBook"] = basic_info["priceToBook"] = pb

    emit("[3/5] 計算成長性與財務安全（兩者不合併）")
    _checkpoint(cancel_event, deadline)
    model_stock_info = {
        **basic_info,
        **stock_info,
        "is_etf": is_etf,
        "price_date": price_info["price_date"],
    }
    if is_etf:
        growth_assessment = growth_unavailable(
            "not_applicable", "ETF 不套用公司營收成長模型。"
        )
        etf_inputs = {**stock_info, **basic_info}
        safety_assessment = assess_etf_structure(etf_inputs)
    else:
        # get_revenue_data already queried MOPS and merged labelled fallback
        # months. The model checks continuity itself. Never repeat a failed
        # archive download or fail the entire analysis on a missing month.
        growth_assessment = assess_revenue_growth(revenue_data, model_stock_info)
        safety_assessment = assess_company_safety(
            model_stock_info,
            price_info,
            balance_sheet=balance_sheet,
            financials=financials,
            financial_snapshot=financial_snapshot,
        )
    model_assessments = {
        "growth": growth_assessment,
        "safety": safety_assessment,
        "combined_rating": None,
        "separation_note": "成長性與財務安全可能互相衝突，系統不將兩者平均成單一總分。",
    }
    _checkpoint(cancel_event, deadline)

    emit("[4/5] 取得新聞、股利、行事曆與同業")
    _checkpoint(cancel_event, deadline)
    news_data = (
        NewsAggregator().collect(stock_info)
        if include_news
        else {
            "items": [],
            "sentiment": {},
            "provider_status": {},
            "sentiment_method": "disabled",
        }
    )
    dividend_data = get_dividend_data(stock_id, market=market, snapshot=snapshot)
    # Keep the dividend numerator cached, reprice it for this snapshot.
    dividend_data = dict(dividend_data)
    price = basic_info.get("current_price")
    if price and price > 0 and dividend_data.get("has_dividend"):
        dividend_data["current_price"] = price
        for item in dividend_data.get("history", []):
            if item.get("year") == dividend_data.get("last_completed_year"):
                dividend_data["latest_yield"] = round(item["dividend"] / price * 100, 2)
        if dividend_data.get("ytd_dividend"):
            dividend_data["ytd_yield"] = round(
                dividend_data["ytd_dividend"] / price * 100, 2
            )
    calendar_events = get_calendar_events(
        stock_id,
        market=market,
        dividend_history=dividend_data.get("history"),
        dividend_events=dividend_data.get("events"),
        snapshot=snapshot,
    )
    peers_data = get_peers_comparison(
        stock_id,
        stock_info.get("industry", ""),
        market=market,
        target_data={
            **price_info,
            **basic_info,
            "dividendYield": price_info.get("dividendYield"),
            "_info_fetched_at": getattr(snapshot, "info_fetched_at", None),
        },
    )

    emit("[5/5] 組裝分析結果")
    _checkpoint(cancel_event, deadline)
    if financial_issue:
        # Use the status only for presentation, never as model input.
        financial_snapshot = {"status": "unavailable", "note": financial_issue}
    preview = _build_preview(
        basic_info,
        stock_info,
        price_data,
        price_info,
        revenue_data,
        revenue_chart,
        eps_data,
        eps_chart,
        news_data,
        valuation,
        dividend_data,
        calendar_events,
        peers_data,
        model_assessments,
        financial_snapshot,
        snapshot.created_at,
    )
    if preview_callback:
        preview_callback(preview)
    output_path = None
    report_context = {
        "stock_info": {**basic_info, **(preview.get("etf_data") or {})},
        "price_data": price_data,
        "price_info": price_info,
        "revenue_data": revenue_data,
        "revenue_chart": revenue_chart,
        "eps_data": eps_data,
        "eps_chart": eps_chart,
        "news_data": news_data,
        "valuation_analysis": valuation,
        "dividend_data": dividend_data,
        "peers_data": peers_data,
        "supplemental_sources": preview["data_provenance"]["supplemental"],
        "financial_snapshot": financial_snapshot,
        "model_assessments": model_assessments,
    }
    if generate_report:
        emit("[5/5] 分析結果已可查看，正在產生 PDF 報告")

        def guarded_report_progress(current, total, section):
            _checkpoint(cancel_event, deadline)
            if report_progress:
                report_progress(current, total, section)

        output_path = PDFReport(
            **report_context,
            progress_callback=guarded_report_progress,
            language=language,
        ).generate()
    _checkpoint(cancel_event, deadline)
    return AnalysisResult(
        stock_info=stock_info,
        preview=preview,
        output_path=output_path,
        valuation=valuation,
        report_context=report_context,
        chart_language=language,
    )


def generate_report(
    result: AnalysisResult,
    *,
    language: str = "zh-TW",
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    cancel_event=None,
    deadline: Optional[float] = None,
) -> str:
    _checkpoint(cancel_event, deadline)
    if not result.report_context:
        raise AnalysisError("分析資料已過期，請重新執行分析後再產生 PDF。")

    def guarded_progress(current, total, section):
        _checkpoint(cancel_event, deadline)
        if progress_callback:
            progress_callback(current, total, section)

    context = result.report_context.copy()
    language = "en" if language == "en" else "zh-TW"
    with tempfile.TemporaryDirectory(prefix="twstock-pdf-") as directory:
        if language != result.chart_language:
            # Render translated charts from the same observations, without touching
            # the original preview or fetching a new market snapshot.
            ticker = result.stock_info["stock_id"]
            options = {"artifact_dir": directory, "language": language}
            prices = {}
            for period, series in context["price_data"].items():
                _checkpoint(cancel_event, deadline)
                translated = series.copy()
                if series.get("chart"):
                    translated["chart"] = _plot_price_chart(
                        series["df"], ticker, period, **options
                    )
                translated.pop("charts", None)
                prices[period] = translated
            context["price_data"] = prices
            for kind, plot in (
                ("revenue", _plot_revenue_chart),
                ("eps", _plot_eps_chart),
            ):
                _checkpoint(cancel_event, deadline)
                if context.get(f"{kind}_chart"):
                    context[f"{kind}_chart"] = plot(
                        context[f"{kind}_data"], ticker, **options
                    )
        _checkpoint(cancel_event, deadline)
        return PDFReport(
            **context,
            progress_callback=guarded_progress,
            language=language,
        ).generate()
