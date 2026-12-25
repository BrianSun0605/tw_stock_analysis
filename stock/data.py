import math
import os
import re
import tempfile
import threading
import uuid
from functools import wraps
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
import requests
import yfinance as yf

from config import (
    HEADERS,
    TIMEOUT,
    CHART_DIR,
    MPL_FONT_PATH,
)
from utils.cache import cache_get, cache_set
from stock.yf_errors import YFINANCE_EXCEPTIONS
from stock.availability import MAX_AGE, mark, reconcile
from stock.official_financials import (
    OfficialSourceError,
    get_official_revenue,
)
from stock.finmind import (
    FinMindSourceError,
    get_daily_prices,
    get_monthly_revenue_history as get_finmind_monthly_revenue_history,
    get_quarterly_eps as get_finmind_quarterly_eps,
)
from stock.mops_history import _enrich_comparisons, get_monthly_revenue_history
from utils.logger import get_logger

plt.rcParams["axes.unicode_minus"] = False

logger = get_logger(__name__)
_PLOT_LOCK = threading.RLock()


def _plot_locked(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        with _PLOT_LOCK:
            return function(*args, **kwargs)

    return wrapper


def _chart_path(stock_id: str, kind: str, artifact_dir: Optional[str] = None) -> str:
    directory = artifact_dir or CHART_DIR
    os.makedirs(directory, exist_ok=True)
    safe_stock_id = re.sub(r"[^0-9A-Za-z_-]", "_", str(stock_id)) or "unknown"
    return os.path.join(directory, f"{safe_stock_id}_{kind}_{uuid.uuid4().hex}.png")


def _save_chart_atomic(path: str) -> None:
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=os.path.dirname(path), prefix=".chart-", suffix=".tmp", delete=False
        ) as handle:
            temp_path = handle.name
        plt.savefig(temp_path, format="png", dpi=150)
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


ALLOW_HISTOCK_SCRAPING = os.environ.get(
    "TWSTOCK_ALLOW_HISTOCK", ""
).strip().lower() in {"1", "true", "yes"}

_MPL_FP = None
try:
    from matplotlib.font_manager import fontManager, FontProperties

    if os.path.exists(MPL_FONT_PATH):
        fontManager.addfont(MPL_FONT_PATH)
        _MPL_FP = FontProperties(fname=MPL_FONT_PATH)
        _fname = _MPL_FP.get_name()
        plt.rcParams["font.family"] = _fname
    else:
        plt.rcParams["font.sans-serif"] = ["DejaVu Sans"]
except (ImportError, AttributeError) as e:
    logger.warning("matplotlib font init: %s", e)
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans"]


def _suffix(market: Optional[str] = None) -> str:
    return ".TWO" if market in {"上櫃", "興櫃"} else ".TW"


def _yield_as_decimal(
    value: Any, dividend_rate: Any = None, price: Any = None
) -> Optional[float]:
    """Normalize yfinance's version-dependent yield field to a decimal ratio."""
    try:
        if dividend_rate is not None and price is not None and float(price) > 0:
            ratio = float(dividend_rate) / float(price)
            return ratio if math.isfinite(ratio) and ratio >= 0 else None
        if value is None:
            return None
        numeric = float(value)
        if not math.isfinite(numeric) or numeric < 0:
            return None
        return numeric / 100 if numeric > 0.20 else numeric
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _fetch_price_history(snapshot, stock_id, info):
    required = ["high", "low", "close"]
    try:
        history = snapshot.history(period="1y", auto_adjust=False)
        if history is not None and not history.empty:
            history = history.rename(columns=str.lower)
            if set(required).issubset(history.columns):
                history = history.loc[~history.index.duplicated(keep="last")].copy()
                history[required] = history[required].apply(
                    pd.to_numeric, errors="coerce"
                )
                history = history.replace([float("inf"), float("-inf")], float("nan"))
                history = history.dropna(subset=required)
                history = history[
                    (history["low"] > 0)
                    & (history["low"] <= history["close"])
                    & (history["close"] <= history["high"])
                ]
                if not history.empty:
                    return history.sort_index()
    except YFINANCE_EXCEPTIONS as exc:
        logger.warning("Yahoo price history unavailable for %s: %s", stock_id, exc)

    try:
        rows = get_daily_prices(stock_id)
    except FinMindSourceError as exc:
        logger.warning("FinMind prices unavailable for %s: %s", stock_id, exc)
        return pd.DataFrame()
    if not rows:
        return pd.DataFrame()
    info["_price_source"] = "FinMind TaiwanStockPrice"
    frame = pd.DataFrame(rows)
    frame["date"] = pd.to_datetime(frame["date"])
    return frame.set_index("date")


def _price_history(snapshot, stock_id, info):
    frame = _fetch_price_history(snapshot, stock_id, info)
    key = "daily_unadjusted_v1"
    old = cache_get(stock_id, key, max_age_sec=MAX_AGE)
    previous = old.get("rows", []) if isinstance(old, dict) else []
    if not frame.empty:
        frame = frame.loc[~frame.index.duplicated(keep="last")].sort_index()
        if "volume" in frame:
            frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce")
        # Keep the exchange-local calendar day when serialising tz-aware prices.
        fields = [k for k in ("low", "close", "high", "volume") if k in frame]
        rows = [
            {
                "date": day.date().isoformat(),
                **{
                    k: float(v) if pd.notna(v) and math.isfinite(float(v)) else None
                    for k, v in values.items()
                },
            }
            for day, values in frame[fields].tail(370).to_dict("index").items()
        ]
        if not previous or rows[-1]["date"] >= previous[-1]["date"]:
            latest = {row["date"]: row["close"] for row in rows}
            changes = [
                r["date"]
                for r in previous
                if r["date"] in latest and abs(r["close"] - latest[r["date"]]) > 0.005
            ]
            if changes:
                info["_revised_closes"] = changes
            cache_set(
                stock_id,
                key,
                {
                    "rows": rows,
                    "source": info.get("_price_source", "Yahoo Finance"),
                    "fetched_at": datetime.now().astimezone().isoformat(),
                },
            )
            return frame
    if previous:
        last = datetime.fromisoformat(previous[-1]["date"]).date()
        if 0 <= (datetime.now().date() - last).days <= 7:
            info["_price_source"] = old.get("source") or "Yahoo Finance"
            info["_price_stale"] = True
            info["_price_fetched_at"] = old.get("fetched_at")
            restored = pd.DataFrame(previous)
            restored["date"] = pd.to_datetime(restored["date"])
            return restored.set_index("date")
    return frame


def get_price_data(
    stock_id: str,
    periods: Optional[Dict[str, int]] = None,
    market: Optional[str] = None,
    artifact_dir: Optional[str] = None,
    snapshot: Optional[Any] = None,
    language: str = "zh-TW",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if periods is None:
        periods = {"3m": 90, "6m": 180, "1y": 365}
    results: Dict[str, Any] = {}
    ticker_symbol = f"{stock_id}{_suffix(market)}"
    if snapshot is None:
        from services.market_snapshot import MarketDataSnapshot

        snapshot = MarketDataSnapshot(stock_id, market or "")
    try:
        info = dict(snapshot.info() or {})
    except YFINANCE_EXCEPTIONS as exc:
        logger.warning("price info fetch warning for %s: %s", ticker_symbol, exc)
        info = {}
    full_history = _price_history(snapshot, stock_id, info)
    if full_history.empty:
        return {}, info
    latest = pd.Timestamp(full_history.index[-1])
    for label, days in periods.items():
        cutoff = latest - pd.Timedelta(days=days)
        df = full_history[full_history.index >= cutoff].copy()
        if df.empty:
            results[label] = {
                "df": df,
                "chart": None,
                "charts": {},
                "high": None,
                "low": None,
            }
            continue
        chart_path = _plot_price_chart(
            df, stock_id, label, artifact_dir=artifact_dir, language=language
        )
        chart_variants = {}
        if label == "1y":
            chart_variants["full"] = chart_path
            for m in ("price", "ma"):
                chart_variants[m] = _plot_price_chart(
                    df,
                    stock_id,
                    label,
                    mode=m,
                    artifact_dir=artifact_dir,
                    language=language,
                )
        high_idx = df["high"].idxmax()
        low_idx = df["low"].idxmin()
        results[label] = {
            "df": df,
            "chart": chart_path,
            "charts": chart_variants,
            "high": {
                "date": str(high_idx.date()),
                "price": round(float(df.loc[high_idx, "high"]), 2),
            },
            "low": {
                "date": str(low_idx.date()),
                "price": round(float(df.loc[low_idx, "low"]), 2),
            },
        }
    return results, info


@_plot_locked
def _plot_price_chart(
    df: pd.DataFrame,
    stock_id: str,
    label: str,
    mode: str = "full",
    artifact_dir: Optional[str] = None,
    language: str = "zh-TW",
) -> str:
    path = _chart_path(stock_id, f"price_{label}_{mode}", artifact_dir)
    fig, ax1 = plt.subplots(figsize=(10, 4))
    english = language == "en"
    ax1.plot(
        df.index,
        df["close"],
        color="#15669D",
        linewidth=1.5,
        label="Close" if english else "收盤價",
    )
    if mode in ("ma", "full"):
        for period, color, lw, name in [
            (20, "#FF9800", 1, "20-day MA" if english else "20 日均線"),
            (60, "#9C27B0", 1, "60-day MA" if english else "60 日均線"),
            (200, "#F44336", 1, "200-day MA" if english else "200 日均線"),
        ]:
            if len(df) >= period:
                sma = df["close"].rolling(window=period).mean()
                ax1.plot(
                    df.index, sma, color=color, linewidth=lw, alpha=0.7, label=name
                )
    ax1.set_ylabel("Price (TWD)" if english else "價格 (元)", fontsize=11)
    ax1.grid(True, axis="y", alpha=0.24)
    tz = getattr(df.index, "tz", None)
    ax1.xaxis.set_major_locator(mdates.AutoDateLocator(tz=tz, minticks=4, maxticks=9))
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d", tz=tz))
    high = max(df["close"].max(), df["high"].max())
    low = min(df["close"].min(), df["low"].min())
    span = max(high - low, high * 0.02, 0.01)
    bottom = max(0, low - span * 0.1)
    ax1.set_ylim(bottom, high + span * 0.24)
    ax1.fill_between(df.index, df["close"], bottom, alpha=0.075, color="#15669D")
    ax1.legend(loc="upper left", ncol=4, fontsize=9, frameon=False)
    ax1.set_title(
        f"H  {high:,.2f}     L  {low:,.2f}",
        loc="right",
        color="#526779",
        fontsize=11,
        pad=11,
    )
    if mode == "full" and "volume" in df.columns and df["volume"].sum() > 0:
        ax2 = ax1.twinx()
        ax2.bar(df.index, df["volume"] / 1e6, alpha=0.22, color="#526779", width=0.8)
        ax2.set_ylim(0, df["volume"].max() / 1e6 * 3.2)
        ax2.set_ylabel("Volume (millions)" if english else "成交量 (百萬)", fontsize=10)
    labels_map = (
        {"3m": "3 months", "6m": "6 months", "1y": "1 year"}
        if english
        else {"3m": "近3個月", "6m": "近6個月", "1y": "近1年"}
    )
    ax1.set_title(
        f"{stock_id} Price Trend ({labels_map.get(label, label)})"
        if english
        else f"{stock_id} 股價走勢 ({labels_map.get(label, label)})",
        fontsize=13,
        loc="left",
        pad=11,
    )
    plt.tight_layout()
    _save_chart_atomic(path)
    plt.close()
    return path


def get_revenue_data(
    stock_id: str,
    market: Optional[str] = None,
    artifact_dir: Optional[str] = None,
    language: str = "zh-TW",
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    records = []
    try:
        records = get_official_revenue(stock_id, market or "")
    except OfficialSourceError as exc:
        logger.warning("official revenue unavailable for %s: %s", stock_id, exc)
    # TWSE/TPEx OpenAPI publishes the latest month only.  Use the official MOPS
    # archive to supply the preceding months so charts and revenue comparisons
    # do not misleadingly look like missing data just because the current API
    # is a single-period dataset.
    if records:
        latest_record = records[-1]
        try:
            records = get_monthly_revenue_history(
                stock_id,
                end_year=int(latest_record["year"]),
                end_month=int(latest_record["month"]),
                market=market or "",
                months=24,
                latest_record=latest_record,
            )
        except OfficialSourceError as exc:
            logger.warning(
                "official revenue history unavailable for %s; keeping latest month: %s",
                stock_id,
                exc,
            )
    if not records and ALLOW_HISTOCK_SCRAPING:
        try:
            records = _fetch_revenue_histock(stock_id)
        except (requests.RequestException, ValueError, IndexError) as e:
            logger.warning(
                "opt-in HiStock revenue fetch failed for %s: %s", stock_id, e
            )
    # A public-cloud address can be blocked by TWSE/MOPS even though the same
    # official endpoint works for a desktop user.  Use the structured fallback
    # only when the official chain failed to supply the 24-month series needed
    # by charts and the growth model.  Every fallback row carries provenance
    # and a non-official status.
    if len(records) < 24:
        try:
            fallback_records = get_finmind_monthly_revenue_history(stock_id)
        except FinMindSourceError as exc:
            logger.warning(
                "FinMind revenue fallback unavailable for %s: %s", stock_id, exc
            )
        else:
            merged = {
                (int(item["year"]), int(item["month"])): item
                for item in fallback_records
                if item.get("year") and item.get("month")
            }
            # Prefer any direct official/MOPS observation for the same month.
            merged.update(
                {
                    (int(item["year"]), int(item["month"])): item
                    for item in records
                    if item.get("year") and item.get("month")
                }
            )
            records = list(merged.values())
            if fallback_records and any(
                item.get("status") in {"official", "stale"} for item in records
            ):
                _enrich_comparisons(records)
    if not records:
        records = _fetch_revenue_yfinance(stock_id, market)
    records = reconcile(stock_id, "revenue", records)
    records.sort(key=lambda x: (x.get("year", 0), x.get("month", 0)))
    chart_path = _plot_revenue_chart(
        records, stock_id, artifact_dir=artifact_dir, language=language
    )
    return records, chart_path


def _fetch_revenue_histock(stock_id: str) -> List[Dict[str, Any]]:
    url = f"https://histock.tw/stock/{stock_id}/%E6%AF%8F%E6%9C%88%E7%87%9F%E6%94%B6"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(resp.text, "lxml")
    tables = soup.find_all("table")
    records = []
    for table in tables:
        rows = table.find_all("tr")
        if len(rows) < 3:
            continue
        for row in rows[2:]:
            cells = row.find_all("td")
            if len(cells) < 7:
                continue
            date_text = cells[0].get_text(strip=True)
            if not date_text or "/" not in date_text:
                continue
            parts = date_text.split("/")
            if len(parts) != 2:
                continue
            year = int(parts[0])
            month = int(parts[1])
            try:
                revenue = float(cells[1].get_text(strip=True).replace(",", ""))
            except (ValueError, IndexError):
                continue
            try:
                last_year_rev = float(cells[2].get_text(strip=True).replace(",", ""))
            except (ValueError, IndexError):
                last_year_rev = 0
            mom_str = cells[3].get_text(strip=True) if len(cells) > 3 else ""
            yoy_str = cells[4].get_text(strip=True) if len(cells) > 4 else ""
            mom = None
            yoy = None
            try:
                if mom_str:
                    mom = float(mom_str.replace("%", ""))
            except ValueError:
                pass
            try:
                if yoy_str:
                    yoy = float(yoy_str.replace("%", ""))
            except ValueError:
                pass
            records.append(
                {
                    "year": year,
                    "month": month,
                    "source": "HiStock HTML (explicit opt-in)",
                    "revenue": revenue,
                    "prev_month_revenue": None,
                    "last_year_revenue": last_year_rev if last_year_rev > 0 else None,
                    "mom": mom,
                    "yoy": yoy,
                }
            )
    return records


def _fetch_revenue_yfinance(
    stock_id: str, market: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Do not convert annual/TTM revenue into fabricated monthly observations."""
    logger.info("monthly revenue unavailable from yfinance for %s", stock_id)
    return []


@_plot_locked
def _plot_revenue_chart(
    records: List[Dict[str, Any]],
    stock_id: str,
    artifact_dir: Optional[str] = None,
    language: str = "zh-TW",
) -> Optional[str]:
    if not records:
        return None
    path = _chart_path(stock_id, "revenue", artifact_dir)
    # Use a calendar axis so missing months break the lines instead of joining them.
    records = records[-24:]
    values = {r["year"] * 12 + r["month"] - 1: r for r in records}
    periods = range(max(min(values), max(values) - 23), max(values) + 1)
    revenues = [
        values[m]["revenue"] / 1e5 if m in values else float("nan") for m in periods
    ]
    xs = range(len(periods))
    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(10, 6.4), sharex=True, gridspec_kw={"height_ratios": [3, 2]}
    )
    english = language == "en"
    bars = ax1.bar(xs, revenues, color="#3384B9", width=0.67)
    ax1.set_ylabel("Revenue (TWD 100m)" if english else "營收 (億元)", fontsize=12)
    ax1.set_title(
        f"{stock_id} Monthly Revenue" if english else f"{stock_id} 每月營收",
        fontsize=15,
        loc="left",
        pad=13,
    )
    ax1.margins(y=0.2, x=0.025)
    step = max(1, (len(xs) + 6) // 7)
    ticks = list(reversed(range(len(xs) - 1, -1, -step)))
    ax1.bar_label(
        bars,
        labels=[
            f"{v:,.1f}" if i in ticks and periods[i] in values else ""
            for i, v in enumerate(revenues)
        ],
        padding=4,
        fontsize=10,
    )
    for axis in (ax1, ax2):
        axis.grid(True, alpha=0.24, axis="y")
        axis.set_axisbelow(True)
    for field, color, marker, label in (
        ("mom", "#09836F", "o", "MoM" if english else "月增率"),
        ("yoy", "#C85130", "s", "YoY" if english else "年增率"),
    ):
        rates = [values.get(m, {}).get(field) for m in periods]
        if any(rate is not None for rate in rates):
            ax2.plot(
                xs,
                rates,
                color=color,
                marker=marker,
                linewidth=2,
                markersize=5,
                label=label,
            )
    ax2.axhline(y=0, color="#526779", linestyle="--", linewidth=0.8)
    ax2.set_ylabel("Change (%)" if english else "增減率 (%)", fontsize=12)
    ax2.set_xticks(
        ticks, [f"{periods[i] // 12}/{periods[i] % 12 + 1:02d}" for i in ticks]
    )
    if ax2.get_legend_handles_labels()[0]:
        ax2.legend(loc="lower left", bbox_to_anchor=(0, 1), ncol=2, frameon=False)
    else:
        ax2.set_visible(False)
        ax1.tick_params(labelbottom=True)
        ax1.set_position([0.1, 0.1, 0.86, 0.79])
    if ax2.get_visible():
        fig.tight_layout(pad=1.4)
    _save_chart_atomic(path)
    plt.close()
    return path


def get_eps_data(
    stock_id: str,
    market: Optional[str] = None,
    artifact_dir: Optional[str] = None,
    snapshot: Optional[Any] = None,
    official_financials: Optional[Dict[str, Any]] = None,
    language: str = "zh-TW",
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    cached = cache_get(stock_id, "eps_sources_v8", max_age_sec=86400)
    official = official_financials or {}
    latest_expected = int(official.get("year") or 0) * 4 + int(
        official.get("quarter") or 0
    )
    if (
        cached
        and max(int(r["year"]) * 4 + int(r["quarter"]) for r in cached)
        >= latest_expected
    ):
        records = list(cached)
    else:
        records = []
        if ALLOW_HISTOCK_SCRAPING:
            try:
                records = _fetch_eps_histock(stock_id)
            except (requests.RequestException, ValueError, IndexError) as e:
                logger.warning(
                    "opt-in HiStock EPS fetch failed for %s: %s", stock_id, e
                )
        if not records:
            try:
                records = _fetch_eps_yfinance(stock_id, market, snapshot=snapshot)
            except YFINANCE_EXCEPTIONS as e:
                logger.warning(
                    "yfinance quarterly EPS fetch failed for %s: %s", stock_id, e
                )
        # Yahoo's high-level statement object can be empty or incomplete in
        # a hosted environment.  Fill only missing quarters from the
        # explicitly-labelled fallback, retaining Yahoo values where present.
        periods = sorted(
            {int(item["year"]) * 4 + int(item["quarter"]) for item in records}
        )
        if (
            len(periods) < 8
            or periods[-1] - periods[-8] != 7
            or periods[-1] < latest_expected
        ):
            try:
                fallback_records = get_finmind_quarterly_eps(stock_id)
            except FinMindSourceError as exc:
                logger.warning(
                    "FinMind EPS fallback unavailable for %s: %s", stock_id, exc
                )
            else:
                merged = {
                    (int(item["year"]), int(item["quarter"])): item
                    for item in fallback_records
                    if item.get("year") and item.get("quarter")
                }
                for item in records:
                    key = (int(item["year"]), int(item["quarter"]))
                    other = merged.get(key)
                    if other and (
                        item["eps"] * other["eps"] < 0
                        or abs(item["eps"] - other["eps"])
                        > max(0.02, abs(item["eps"]) * 0.05)
                    ):
                        item = mark(item, "fallback", "單季 EPS 來源差異超過容許值。")
                        item["eps_conflict"] = other["eps"]
                    merged[key] = item
                records = list(merged.values())
        records = reconcile(stock_id, "eps", records)
        if records and not any(r.get("status") == "stale" for r in records):
            cache_set(stock_id, "eps_sources_v8", records)
    official_eps = (official_financials or {}).get("official_cumulative_eps")
    if official_eps and official_financials.get("quarter") == 1:
        year = int(official_financials["year"])
        records = [
            record
            for record in records
            if (record.get("year"), record.get("quarter")) != (year, 1)
        ]
        records.append(
            {
                "year": year,
                "quarter": 1,
                "eps": official_eps["value"],
                "label": f"Q1 {year}",
                "source": official_eps["source"],
                "source_url": (official_financials.get("source_urls") or {}).get(
                    "income"
                ),
                "observed_at": official_eps["observed_at"],
                "fetched_at": official_eps["fetched_at"],
                "unit": official_eps["unit"],
                "status": official_eps["status"],
                "note": official_eps.get("note", ""),
                "data_value": official_eps,
            }
        )
    records.sort(key=lambda x: (x["year"], x["quarter"]))
    chart_path = _plot_eps_chart(
        records, stock_id, artifact_dir=artifact_dir, language=language
    )
    return records, chart_path


def _fetch_eps_histock(stock_id: str) -> List[Dict[str, Any]]:
    url = f"https://histock.tw/stock/{stock_id}/%E6%AF%8F%E8%82%A1%E7%9B%88%E9%A4%98"
    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(resp.text, "lxml")
    tables = soup.find_all("table")
    records = []
    for table in tables:
        rows = table.find_all("tr")
        if len(rows) < 6:
            continue
        header_cells = rows[0].find_all(["th", "td"])
        years = []
        for cell in header_cells[1:]:
            year_text = cell.get_text(strip=True)
            if year_text.isdigit():
                years.append(int(year_text))
        if not years:
            continue
        for row in rows[1:]:
            cells = row.find_all(["th", "td"])
            if not cells:
                continue
            label = cells[0].get_text(strip=True)
            if label in ("Q1", "Q2", "Q3", "Q4"):
                q_num = int(label[1])
                for i, year in enumerate(years):
                    if i + 1 < len(cells):
                        try:
                            eps_val = float(cells[i + 1].get_text(strip=True))
                            records.append(
                                {
                                    "year": year,
                                    "quarter": q_num,
                                    "source": "HiStock HTML (explicit opt-in)",
                                    "eps": eps_val,
                                    "label": f"Q{q_num} {year}",
                                }
                            )
                        except (ValueError, IndexError):
                            pass
    return records


def _fetch_eps_yfinance(
    stock_id: str, market: Optional[str] = None, snapshot: Optional[Any] = None
) -> List[Dict[str, Any]]:
    """Read genuine quarterly EPS, deriving it only from matching quarter NI/shares."""
    if snapshot is None:
        frame = yf.Ticker(f"{stock_id}{_suffix(market)}").quarterly_income_stmt
    else:
        frame = snapshot.quarterly_income_stmt()
    if frame is None or frame.empty:
        return []

    eps_rows = [row for row in ("Basic EPS", "Diluted EPS") if row in frame.index]
    # Prefer a matched share basis. A common-income proxy is the last resort.
    earnings_pairs = [
        ("Net Income Common Stockholders", "Basic Average Shares"),
        ("Diluted NI Availto Com Stockholders", "Diluted Average Shares"),
        ("Net Income Common Stockholders", "Diluted Average Shares"),
    ]
    records: Dict[tuple[int, int], Dict[str, Any]] = {}
    frame = frame.loc[~frame.index.duplicated(), ~frame.columns.duplicated()]
    frame = frame.apply(pd.to_numeric, errors="coerce").replace(
        [float("inf"), float("-inf")], float("nan")
    )
    for column in frame.columns:
        timestamp = pd.to_datetime(column, errors="coerce")
        if pd.isna(timestamp) or timestamp.month not in (3, 6, 9, 12):
            continue
        year = int(timestamp.year)
        quarter = (int(timestamp.month) - 1) // 3 + 1
        value = None
        basis = ""
        for row in eps_rows:
            candidate = frame.loc[row, column]
            if pd.notna(candidate):
                value, basis = float(candidate), row
                break
        if value is None:
            for income_label, shares_label in earnings_pairs:
                if income_label not in frame.index or shares_label not in frame.index:
                    continue
                income = frame.loc[income_label, column]
                shares = frame.loc[shares_label, column]
                if pd.notna(income) and pd.notna(shares) and shares > 0:
                    value = float(income) / float(shares)
                    basis = f"{income_label} / {shares_label}"
                    break
        if value is None or not math.isfinite(value):
            continue
        records[(year, quarter)] = {
            "year": year,
            "quarter": quarter,
            "eps": round(float(value), 4),
            "label": f"Q{quarter} {year}",
            "source": "Yahoo Finance quarterly_income_stmt",
            "source_url": "https://finance.yahoo.com/",
            "observed_at": timestamp.date().isoformat(),
            "fetched_at": getattr(
                snapshot, "created_at", datetime.now().astimezone().isoformat()
            ),
            "unit": "TWD_per_share",
            "status": "fallback",
            "note": f"Yahoo 單季 EPS 採用 {basis}。",
        }
        records[(year, quarter)]["data_value"] = {
            "value": records[(year, quarter)]["eps"],
            "source": records[(year, quarter)]["source"],
            "observed_at": records[(year, quarter)]["observed_at"],
            "fetched_at": records[(year, quarter)]["fetched_at"],
            "unit": records[(year, quarter)]["unit"],
            "currency": "TWD",
            "status": records[(year, quarter)]["status"],
            "note": records[(year, quarter)]["note"],
        }
    return sorted(records.values(), key=lambda item: (item["year"], item["quarter"]))


@_plot_locked
def _plot_eps_chart(
    records: List[Dict[str, Any]],
    stock_id: str,
    artifact_dir: Optional[str] = None,
    language: str = "zh-TW",
) -> Optional[str]:
    if not records:
        return None
    path = _chart_path(stock_id, "eps", artifact_dir)
    records = records[-20:]
    labels = [f"{r['year']} Q{r['quarter']}" for r in records]
    eps_values = [r["eps"] for r in records]
    fig, ax = plt.subplots(figsize=(10, 6.4))
    colors = ["#148777" if v >= 0 else "#C85130" for v in eps_values]
    bars = ax.bar(range(len(records)), eps_values, color=colors, width=0.62)
    ax.axhline(y=0, color="#526779", linewidth=0.8)
    english = language == "en"
    ax.set_ylabel("EPS (TWD)" if english else "EPS (元)", fontsize=12)
    step = max(1, (len(records) + 9) // 10)
    ticks = list(reversed(range(len(records) - 1, -1, -step)))
    ax.set_xticks(
        ticks, [labels[i] for i in ticks], rotation=35, ha="right", fontsize=11
    )
    ax.margins(y=0.18, x=0.025)
    ax.bar_label(
        bars,
        fmt="%.2f",
        padding=4,
        fontsize=10,
        rotation=90 if max(map(abs, eps_values)) >= 10 and len(records) > 12 else 0,
    )
    ax.grid(True, alpha=0.24, axis="y")
    ax.set_axisbelow(True)
    ax.set_title(
        f"{stock_id} Quarterly EPS" if english else f"{stock_id} 各季 EPS",
        fontsize=15,
        loc="left",
        pad=13,
    )
    fig.tight_layout(pad=1.4)
    _save_chart_atomic(path)
    plt.close()
    return path


def get_basic_stock_info(
    stock_id: str, stock_info: Dict[str, Any], snapshot: Optional[Any] = None
) -> Dict[str, Any]:
    # The official security registry is authoritative for the product type.
    # Do not make ETF handling depend on Yahoo responding successfully: without
    # this early flag a transient Yahoo failure sends an ETF down the company
    # revenue/EPS and financial-statement pipeline.
    is_official_etf = stock_info.get("asset_type") == "etf"
    result: Dict[str, Any] = {
        "stock_id": stock_id,
        "name": stock_info.get("name", ""),
        "industry": stock_info.get("industry", ""),
        "market": stock_info.get("market", ""),
        "is_etf": is_official_etf,
        "report_date": datetime.now().strftime("%Y年%m月%d日"),
    }
    if is_official_etf:
        # These registry fields come from TWSE/TPEx official ETF sources.  They
        # remain useful when Yahoo omits ETF metadata, especially TPEx's AUM.
        for field in (
            "fund_type",
            "tracking_index",
            "official_source",
            "source_updated_at",
        ):
            if stock_info.get(field) not in (None, ""):
                result[field] = stock_info[field]
        if stock_info.get("aum") is not None:
            result["total_assets"] = stock_info["aum"]
    try:
        mkt = stock_info.get("market", "")
        if snapshot is None:
            from services.market_snapshot import MarketDataSnapshot

            snapshot = MarketDataSnapshot(stock_id, mkt)
        info = snapshot.info()
        if "longName" in info and info["longName"]:
            result["name_en"] = info["longName"]
            if not result["name"]:
                result["name"] = info["longName"]
        if "sector" in info and info["sector"]:
            result["sector"] = info["sector"]
            if not result["industry"]:
                result["industry"] = info["sector"]
        if not result.get("market") and info.get("market"):
            result["market"] = info["market"]
        qt = info.get("quoteType", "")
        result["is_etf"] = is_official_etf or qt == "ETF"
        if "currentPrice" in info and info["currentPrice"] is not None:
            result["current_price"] = info["currentPrice"]
        elif "regularMarketPrice" in info and info["regularMarketPrice"] is not None:
            result["current_price"] = info["regularMarketPrice"]
        if "previousClose" in info:
            result["prev_close"] = info["previousClose"]
        if "marketCap" in info:
            result["market_cap"] = info["marketCap"]
        if "fiftyTwoWeekHigh" in info:
            result["52w_high"] = info["fiftyTwoWeekHigh"]
        if "fiftyTwoWeekLow" in info:
            result["52w_low"] = info["fiftyTwoWeekLow"]
        if "longBusinessSummary" in info and info["longBusinessSummary"]:
            result["description"] = info["longBusinessSummary"]
        if "sector" in info and info["sector"]:
            result["sector"] = info["sector"]
        if "website" in info and info["website"]:
            result["website"] = info["website"]
        if "country" in info and info["country"]:
            result["country"] = info["country"]
        if "city" in info and info["city"]:
            result["city"] = info["city"]
        if "phone" in info and info["phone"]:
            result["phone"] = info["phone"]
        if "fullTimeEmployees" in info and info["fullTimeEmployees"]:
            result["employees"] = info["fullTimeEmployees"]

        market_change = info.get("regularMarketChange")
        previous_close = info.get("previousClose")
        if market_change is not None and previous_close and previous_close > 0:
            result["day_change_pct"] = round(
                float(market_change) / float(previous_close) * 100, 2
            )

        for field in [
            "grossMargins",
            "operatingMargins",
            "profitMargins",
            "returnOnEquity",
            "returnOnAssets",
            "debtToEquity",
            "totalDebt",
            "totalCash",
            "freeCashflow",
            "operatingCashflow",
            "revenueGrowth",
            "earningsGrowth",
            "revenuePerShare",
            "bookValue",
            "priceToBook",
            "dividendYield",
            "payoutRatio",
            "beta",
            "fiftyTwoWeekHigh",
            "fiftyTwoWeekLow",
            "fiftyDayAverage",
            "twoHundredDayAverage",
            "shortRatio",
            "shortPercentOfFloat",
            "heldPercentInstitutions",
        ]:
            if field in info and info[field] is not None:
                if field == "dividendYield":
                    normalized_yield = _yield_as_decimal(
                        info[field],
                        info.get("dividendRate"),
                        info.get("currentPrice") or info.get("regularMarketPrice"),
                    )
                    if normalized_yield is not None:
                        result[field] = normalized_yield
                else:
                    result[field] = info[field]

        # ETF-specific fields
        if result["is_etf"]:
            try:
                nav = float(info.get("navPrice"))
            except (ValueError, TypeError, OverflowError):
                nav = None
            if nav and math.isfinite(nav) and nav > 0:
                result["nav_price"] = nav
            if "annualReportExpenseRatio" in info:
                result["expense_ratio"] = info["annualReportExpenseRatio"]
            if info.get("totalAssets") is not None:
                result["total_assets"] = info["totalAssets"]
            if "category" in info:
                result["etf_category"] = info["category"]
            if "fundFamily" in info:
                result["fund_family"] = info["fundFamily"]
            if "averageVolume" in info:
                result["avg_volume"] = info["averageVolume"]
            if "yield" in info:
                result["etf_yield"] = _yield_as_decimal(
                    info["yield"],
                    info.get("dividendRate"),
                    info.get("currentPrice") or info.get("regularMarketPrice"),
                )
    except YFINANCE_EXCEPTIONS as e:
        logger.warning("basic stock info fetch error for %s: %s", stock_id, e)
    if not result["name"]:
        result["name"] = stock_info.get("name", stock_id)
    return result
