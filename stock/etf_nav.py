"""Pair end-of-day NAV with a dated closing observation, never an intraday quote."""

import csv
import io
import math
import re
import threading
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests

from utils.cache import cache_get, cache_set

# Securities and Futures Bureau, fund daily NAV, https://data.gov.tw/dataset/11109
NAV_URL = "https://www.sitca.org.tw/MemberK0000/F/03/nav.csv"
_NAV_LOCK = threading.Lock()
TAIPEI = ZoneInfo("Asia/Taipei")


def _nav_day(raw):
    try:
        if isinstance(raw, bool) or not raw:
            return None
        if isinstance(raw, (float, int)):
            if raw > 10**12:
                raw /= 1000
            return datetime.fromtimestamp(raw, TAIPEI).date()
        stamp = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        return stamp.astimezone(TAIPEI).date() if stamp.tzinfo else stamp.date()
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def align_nav(basic, info, price_data, today: date | None = None):
    """Use only an explicit NAV date. A fetch time is not a valuation date."""
    today = today or datetime.now(TAIPEI).date()
    day = _nav_day(
        info.get("navPriceDate") or info.get("navDate") or basic.get("nav_date")
    )
    result = {
        "premium_pct": None,
        "nav_date": day.isoformat() if day else None,
        "nav_status": "missing",
        "nav_close": None,
    }
    try:
        nav = float(basic.get("nav_price"))
    except (TypeError, ValueError, OverflowError):
        return result
    if nav <= 0 or not math.isfinite(nav):
        return result
    if str(info.get("currency") or "TWD").upper() != "TWD":
        return {**result, "nav_status": "currency_mismatch"}
    if day is None:
        return {**result, "nav_status": "undated"}
    if day > today or (today - day).days > 7 or info.get("_price_stale"):
        return {**result, "nav_status": "stale"}
    for period in ("1y", "6m", "3m"):
        frame = price_data.get(period, {}).get("df")
        if frame is None or frame.empty or "close" not in frame:
            continue
        # Only the latest close can enter the current ETF screen.
        if frame.index[-1].date() != day:
            break
        # The current trading day's daily candle may still be provisional.
        if day == today and datetime.now(TAIPEI).hour < 14:
            return {**result, "nav_status": "pending_close"}
        try:
            close = float(frame["close"].iloc[-1])
        except (TypeError, ValueError, OverflowError):
            break
        if math.isfinite(close) and close > 0:
            return {
                **result,
                "nav_status": "matched",
                "nav_close": close,
                "premium_pct": round((close / nav - 1) * 100, 4),
            }
        break
    return {**result, "nav_status": "mismatch"}


def _fund_date(text):
    match = re.fullmatch(r"(\d{3,4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if not match:
        match = re.fullmatch(r"(\d{3,4})(\d{2})(\d{2})", text)
    if not match:
        return None
    y, m, d = match.groups()
    try:
        return date(int(y) + (1911 if len(y) == 3 else 0), int(m), int(d))
    except ValueError:
        return None


def _parse_fund_nav(raw):
    """Index only TWD units by beneficiary certificate code, preserving leading zeroes."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp950")
    rows = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    names = [key.strip() for key in rows.fieldnames or []]
    required = {"日期", "受益憑證代號", "幣別", "基金淨值"}
    if len(set(names)) != len(names) or not required.issubset(names):
        return {}
    rows.fieldnames = names
    latest = {}
    for row in rows:
        if None in row or any(row[k] is None for k in required):
            continue
        code = row["受益憑證代號"].strip().upper()
        if not re.fullmatch(r"\d{4,6}[A-Z]?", code):
            continue
        if row["幣別"].strip().upper() not in {
            "新台幣",
            "台幣",
            "新臺幣",
            "臺幣",
            "TWD",
            "NTD",
        }:
            continue
        day = _fund_date(row["日期"].strip())
        try:
            nav = float(row["基金淨值"].strip().replace(",", ""))
        except ValueError:
            continue
        if not day or not math.isfinite(nav) or nav <= 0:
            continue
        old = latest.get(code)
        if old is None or day.isoformat() > old["nav_date"]:
            latest[code] = {"nav_date": day.isoformat(), "nav_price": nav}
        elif day.isoformat() == old["nav_date"] and nav != old["nav_price"]:
            old["nav_price"] = None  # Ambiguous unit class or conflicting publication.
    return {
        code: entry for code, entry in latest.items() if entry["nav_price"] is not None
    }


def _published_nav(stock_id):
    # One market-wide download serves successive ETF lookups.
    with _NAV_LOCK:
        cached = cache_get("SITCA", "daily_nav_v1", max_age_sec=900)
        if isinstance(cached, dict):
            return cached.get(stock_id)
        try:
            with requests.get(NAV_URL, timeout=(3, 5), stream=True) as response:
                response.raise_for_status()
                payload = bytearray()
                for chunk in response.iter_content(65536):
                    payload.extend(chunk)
                    if len(payload) > 8_000_000:
                        raise ValueError("Oversized fund publication")
            entries = _parse_fund_nav(payload)
        except (requests.RequestException, ValueError, csv.Error):
            entries = {}
        # A temporary outage must not create a new HTTP request for every ticker.
        cache_set("SITCA", "daily_nav_v1", entries)
        return entries.get(stock_id)


def resolve_nav(stock_id, basic, info, price_data, today=None):
    """Keep value, date and source together even if Yahoo omits NAV metadata."""
    yahoo = align_nav(basic, info, price_data, today)
    if str(info.get("currency") or "TWD").upper() != "TWD":
        return {
            **yahoo,
            "nav_price": None,
            "nav_status": "currency_mismatch",
            "nav_source": None,
        }
    published = _published_nav(stock_id)
    if published:
        result = align_nav(
            published, {"_price_stale": info.get("_price_stale")}, price_data, today
        )
        if result["nav_status"] == "matched" or yahoo["nav_status"] != "matched":
            return {**published, **result, "nav_source": "SITCA"}
    return {**yahoo, "nav_source": "Yahoo Finance" if basic.get("nav_price") else None}
