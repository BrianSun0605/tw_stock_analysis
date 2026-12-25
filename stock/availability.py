"""Provider cooldowns and bounded recovery of previously checked observations."""

import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from utils.cache import cache_get, cache_set


_UNTIL = {}
_LOCK = threading.Lock()
MAX_AGE = 7 * 86400


def cooling_down(provider):
    with _LOCK:
        return time.monotonic() < _UNTIL.get(provider, 0)


def pause(provider, retry_after=None):
    try:
        seconds = int(retry_after)
    except (TypeError, ValueError, OverflowError):
        try:
            when = parsedate_to_datetime(str(retry_after))
            seconds = (when - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            seconds = 60
    with _LOCK:
        deadline = time.monotonic() + max(1, min(seconds, 86400))
        _UNTIL[provider] = max(deadline, _UNTIL.get(provider, 0))


def yahoo_call(fetch):
    if cooling_down("yahoo"):
        raise TimeoutError("Yahoo Finance rate-limit cooldown")
    try:
        return fetch()
    except Exception as exc:
        response = getattr(exc, "response", None)
        if (
            type(exc).__name__ == "YFRateLimitError"
            or getattr(response, "status_code", None) == 429
        ):
            pause("yahoo", (getattr(response, "headers", {}) or {}).get("Retry-After"))
            raise TimeoutError("Yahoo Finance rate limit") from exc
        raise


def mark(row, status, message):
    note = " ".join(filter(None, (row.get("note"), message)))
    result = {**row, "status": status, "note": note}
    if row.get("data_value"):
        result["data_value"] = {**row["data_value"], "status": status, "note": note}
    return result


def reconcile(stock_id, series, rows):
    """Track corrections and avoid overwriting a good series with a truncated refresh."""
    # Undated observations are not a trustworthy recovery snapshot.
    if rows and not any(r.get("observed_at") and r.get("fetched_at") for r in rows):
        return rows
    name = "recovery_v1_" + series
    old = cache_get(stock_id, name, max_age_sec=MAX_AGE)
    previous = old if isinstance(old, list) else []
    period = "quarter" if series == "eps" else "month"

    def key(row):
        return int(row["year"]), int(row[period])

    history = {key(r): r for r in previous}
    current = {key(r): r for r in rows}
    if history:
        earliest = min(current, default=None)
        # A temporary regression cannot reset the original seven-day lifetime.
        for k, row in history.items():
            if k not in current and (earliest is None or k >= earliest):
                current[k] = mark(row, "stale", "更新缺漏，沿用七日內留存的舊資料。")
    for k in current.keys() & history.keys():
        row, prior = current[k], history[k]
        if row.get(series) != prior.get(series):
            current[k] = {
                **mark(row, row.get("status", "fallback"), "此期數值與前次快照不同。"),
                "revision": {"previous": prior.get(series), "current": row.get(series)},
            }
        elif prior.get("revision"):
            current[k] = {**row, "revision": prior["revision"]}
    result = [current[k] for k in sorted(current)]
    if result and not any(r.get("status") == "stale" for r in result):
        cache_set(stock_id, name, result)
    return result
