import math
import threading
from datetime import datetime, timezone
from typing import Any, Dict

import pandas as pd
import yfinance as yf

from stock.availability import yahoo_call
from stock.data import _suffix
from stock.yf_errors import YFINANCE_EXCEPTIONS


_MISSING = object()


class MarketDataSnapshot:
    """One-analysis lazy cache around a single yfinance Ticker instance."""

    def __init__(self, stock_id: str, market: str = ""):
        self.stock_id = stock_id
        self.market = market
        self.symbol = f"{stock_id}{_suffix(market)}"
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.info_fetched_at = None
        self._ticker = yf.Ticker(self.symbol)
        self._values: Dict[str, Any] = {}
        self._failed = set()
        self._history: Dict[tuple, pd.DataFrame] = {}
        self._lock = threading.RLock()

    def _property(self, key: str, attribute: str):
        with self._lock:
            value = self._values.get(key, _MISSING)
            if value is _MISSING:
                if key in self._failed:
                    raise TimeoutError(f"Yahoo {key} unavailable in this snapshot")
                try:
                    value = yahoo_call(lambda: getattr(self._ticker, attribute))
                except YFINANCE_EXCEPTIONS:
                    self._failed.add(key)
                    raise
                if key == "info":
                    self.info_fetched_at = datetime.now(timezone.utc).isoformat()
                self._values[key] = value
            return value

    def info(self) -> Dict[str, Any]:
        value = self._property("info", "info")
        if not isinstance(value, dict):
            return {}
        # yfinance occasionally returns strings, placeholders or NaN.
        info = value.copy()
        for key in (
            "currentPrice",
            "regularMarketPrice",
            "regularMarketChange",
            "previousClose",
            "annualReportExpenseRatio",
            "navPrice",
            "totalAssets",
            "averageVolume",
            "marketCap",
            "bookValue",
            "trailingEps",
            "trailingPE",
            "dividendRate",
            "dividendYield",
            "yield",
            "returnOnEquity",
            "returnOnAssets",
            "profitMargins",
            "operatingMargins",
            "grossMargins",
            "revenueGrowth",
            "earningsGrowth",
            "debtToEquity",
            "payoutRatio",
            "beta",
            "priceToBook",
        ):
            if key not in info:
                continue
            try:
                number = float(info[key])
            except (TypeError, ValueError, OverflowError):
                number = math.nan
            if (
                not math.isfinite(number)
                or isinstance(info[key], bool)
                or (
                    key
                    in {
                        "currentPrice",
                        "regularMarketPrice",
                        "previousClose",
                        "navPrice",
                    }
                    and number <= 0
                )
            ):
                info.pop(key)
            else:
                info[key] = number
        return info

    def history(self, **kwargs) -> pd.DataFrame:
        key = tuple(sorted(kwargs.items()))
        with self._lock:
            if key not in self._history:
                frame = yahoo_call(lambda: self._ticker.history(**kwargs))
                if (
                    not isinstance(frame, pd.DataFrame)
                    or not isinstance(frame.index, pd.DatetimeIndex)
                    or not frame.columns.is_unique
                ):
                    frame = pd.DataFrame()
                else:
                    frame = frame.loc[frame.index.notna()].copy()
                    for column in ("Close", "Volume", "Dividends"):
                        if column in frame:
                            frame[column] = pd.to_numeric(
                                frame[column], errors="coerce"
                            ).replace([math.inf, -math.inf], math.nan)
                self._history[key] = frame
            return self._history[key]

    def quarterly_income_stmt(self) -> pd.DataFrame:
        value = self._property("quarterly_income_stmt", "quarterly_income_stmt")
        return value if value is not None else pd.DataFrame()

    def balance_sheet(self) -> pd.DataFrame:
        value = self._property("balance_sheet", "balance_sheet")
        return value if value is not None else pd.DataFrame()

    def financials(self) -> pd.DataFrame:
        value = self._property("financials", "financials")
        return value if value is not None else pd.DataFrame()

    def cashflow(self) -> pd.DataFrame:
        value = self._property("cashflow", "cashflow")
        return value if isinstance(value, pd.DataFrame) else pd.DataFrame()
