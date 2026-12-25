import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any, Dict, Optional

from stock.yf_errors import YFINANCE_EXCEPTIONS
from utils.cache import cache_get, cache_set
from utils.logger import get_logger

logger = get_logger(__name__)
_DIV_CACHE_TTL = 43200


def get_dividend_data(
    stock_id: str,
    market: Optional[str] = None,
    snapshot: Optional[Any] = None,
) -> Dict[str, Any]:
    cached = cache_get(stock_id, "dividend_v4", max_age_sec=_DIV_CACHE_TTL)
    if cached is not None:
        return cached
    try:
        if snapshot is None:
            from services.market_snapshot import MarketDataSnapshot

            snapshot = MarketDataSnapshot(stock_id, market or "")
        history_frame = snapshot.history(period="10y", auto_adjust=False).sort_index()
        if history_frame.empty or "Dividends" not in history_frame:
            return _empty_result()
        positive = history_frame["Dividends"][history_frame["Dividends"] > 0]
        if positive.empty:
            return _empty_result()

        events = [
            {
                "date": index.date().isoformat(),
                "year": int(index.year),
                "month": int(index.month),
                "dividend": round(float(amount), 4),
            }
            for index, amount in positive.items()
        ]
        yearly: Dict[int, float] = {}
        months: Dict[int, set[int]] = {}
        for event in events:
            year = event["year"]
            yearly[year] = yearly.get(year, 0.0) + event["dividend"]
            months.setdefault(year, set()).add(event["month"])

        current_year = datetime.now(ZoneInfo("Asia/Taipei")).year
        completed_years = sorted(
            (year for year in yearly if year < current_year), reverse=True
        )
        history = [
            {
                "year": year,
                "dividend": round(yearly[year], 4),
                "months": sorted(months[year]),
                "status": "complete",
            }
            for year in completed_years
        ]
        if current_year in yearly:
            history.insert(
                0,
                {
                    "year": current_year,
                    "dividend": round(yearly[current_year], 4),
                    "months": sorted(months[current_year]),
                    "status": "ytd",
                },
            )

        consecutive = 0
        last_complete_year = current_year - 1
        oldest_covered_year = int(history_frame.index.min().year)
        for year in range(last_complete_year, oldest_covered_year - 1, -1):
            if yearly.get(year, 0) <= 0:
                break
            consecutive += 1

        try:
            info = snapshot.info()
        except YFINANCE_EXCEPTIONS:
            info = {}
        current_price = info.get("currentPrice") or info.get("regularMarketPrice")
        if current_price is None and "Close" in history_frame:
            current_price = history_frame["Close"].iloc[-1]
        if current_price is not None and (
            not math.isfinite(float(current_price)) or float(current_price) <= 0
        ):
            current_price = None
        elif current_price is not None:
            current_price = float(current_price)

        # Never pull an older payment forward to fill a missing calendar year.
        last_complete_dividend = yearly.get(last_complete_year)
        latest_yield = (
            round(last_complete_dividend / current_price * 100, 2)
            if last_complete_dividend is not None and current_price
            else None
        )
        ytd_dividend = round(yearly.get(current_year, 0), 4)
        ytd_yield = (
            round(ytd_dividend / current_price * 100, 2)
            if ytd_dividend and current_price
            else None
        )

        annual_yields = []
        if "Close" in history_frame:
            for year in range(last_complete_year - 2, last_complete_year + 1):
                prices = history_frame.loc[
                    history_frame.index.year == year, "Close"
                ].dropna()
                if (
                    not prices.empty
                    and prices.index[0].month == 1
                    and prices.index[-1].month == 12
                    and year in yearly
                    and math.isfinite(prices.iloc[-1])
                    and prices.iloc[-1] > 0
                ):
                    annual_yields.append(yearly[year] / prices.iloc[-1] * 100)
        avg_yield = (
            round(sum(annual_yields) / 3, 2) if len(annual_yields) == 3 else None
        )

        result = {
            "has_dividend": True,
            "source": "Yahoo Finance history",
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "observed_at": history_frame.index[-1].date().isoformat(),
            "events": events,
            "history": history,
            "consecutive_years": consecutive,
            "latest_yield": latest_yield,
            "latest_yield_basis": "last_completed_year",
            "last_completed_year": last_complete_year
            if last_complete_dividend is not None
            else None,
            "ytd_dividend": ytd_dividend,
            "ytd_yield": ytd_yield,
            "avg_yield_3y": avg_yield,
            "current_price": round(float(current_price), 2) if current_price else None,
        }
        cache_set(stock_id, "dividend_v4", result)
        return result
    except YFINANCE_EXCEPTIONS as exc:
        logger.warning(
            "dividend data fetch failed for %s: %s", stock_id, exc, exc_info=True
        )
        return _empty_result()


def _empty_result() -> Dict[str, Any]:
    return {
        "has_dividend": False,
        "events": [],
        "history": [],
        "consecutive_years": 0,
        "latest_yield": None,
        "latest_yield_basis": None,
        "last_completed_year": None,
        "ytd_dividend": 0,
        "ytd_yield": None,
        "avg_yield_3y": None,
        "current_price": None,
    }
