"""Comparable annual inputs for the quality screens, independent of the YTD feed."""

from __future__ import annotations

import math
from datetime import date

import pandas as pd


def _columns(frame):
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return {}
    # A repeated fiscal period cannot be disambiguated here.
    columns = {}
    for column in frame.columns:
        stamp = pd.to_datetime(column, errors="coerce")
        if pd.notna(stamp):
            key = stamp.date()
            columns[key] = column if key not in columns else None
    return {key: value for key, value in columns.items() if value is not None}


def _amount(frame, column, *labels):
    if column is None:
        return None
    for label in labels:
        if label not in frame.index:
            continue
        value = frame.loc[label, column]
        if isinstance(value, (pd.Series, bool)):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(number):
            return number
    return None


def _ratio(numerator, denominator):
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def _prior(period):
    return (pd.Timestamp(period) - pd.DateOffset(years=1)).date()


def annual_inputs(balance, income, cashflow):
    bs, inc, cf = map(_columns, (balance, income, cashflow))
    if not bs or not inc or max(bs) != max(inc):
        return {}
    current = max(bs)
    if current > date.today():
        return {}

    def read(period):
        def assets_at(end):
            return _amount(balance, bs.get(end), "Total Assets")

        assets = assets_at(period)
        opening = assets_at(_prior(period))
        average = (
            (assets + opening) / 2
            if assets and assets > 0 and opening and opening > 0
            else None
        )
        b, i, c = bs.get(period), inc.get(period), cf.get(period)
        net = _amount(
            income,
            i,
            "Net Income From Continuing Operation Net Minority Interest",
            "Net Income",
            "Net Income Common Stockholders",
        )
        revenue = _amount(income, i, "Total Revenue")
        gross = _amount(income, i, "Gross Profit")
        debt = _amount(balance, b, "Long Term Debt")
        current_assets = _amount(balance, b, "Current Assets")
        current_liabilities = _amount(balance, b, "Current Liabilities")
        return {
            "period": period.isoformat(),
            "net": net,
            "assets": assets,
            "current_assets": current_assets,
            "current_liabilities": current_liabilities,
            "retained": _amount(balance, b, "Retained Earnings"),
            "liabilities": _amount(
                balance,
                b,
                "Total Liabilities Net Minority Interest",
                "Total Liabilities",
            ),
            "ebit": _amount(income, i, "EBIT"),
            "sales": revenue,
            "roa": _ratio(net, opening),
            "ocf": _amount(
                cashflow,
                c,
                "Operating Cash Flow",
                "Total Cash From Operating Activities",
            ),
            "issuance": _amount(
                cashflow, c, "Issuance Of Capital Stock", "Common Stock Issuance"
            ),
            "leverage": _ratio(debt, average),
            "current_ratio": _ratio(current_assets, current_liabilities),
            "gross_margin": _ratio(gross, revenue),
            "turnover": _ratio(revenue, opening),
        }

    return {"latest": read(current), "previous": read(_prior(current))}


def quality_signals(annual):
    """Piotroski-style annual screen. Never treat a missing line as a zero."""
    now = annual.get("latest", {})
    prev = annual.get("previous", {})
    signals = []

    def compare(name, a, b=0, *, lower=False):
        passed = None if a is None or b is None else (a < b if lower else a > b)
        signals.append(
            {"name": name, "available": passed is not None, "passed": passed}
        )

    compare("positive_roa", now.get("roa"))
    compare("positive_operating_cashflow", now.get("ocf"))
    compare("improving_roa", now.get("roa"), prev.get("roa"))
    compare("cashflow_exceeds_net_income", now.get("ocf"), now.get("net"))
    compare("lower_leverage", now.get("leverage"), prev.get("leverage"), lower=True)
    compare(
        "improving_current_ratio", now.get("current_ratio"), prev.get("current_ratio")
    )
    issuance = now.get("issuance")
    signals.append(
        {
            "name": "no_new_shares",
            "available": issuance is not None and issuance >= 0,
            "passed": issuance == 0 if issuance is not None and issuance >= 0 else None,
        }
    )
    compare("improving_gross_margin", now.get("gross_margin"), prev.get("gross_margin"))
    compare("improving_asset_turnover", now.get("turnover"), prev.get("turnover"))
    count = sum(signal["available"] for signal in signals)
    return {
        "score": sum(signal["passed"] for signal in signals) if count == 9 else None,
        "available_count": count,
        "coverage": round(count / 9, 2),
        "signals": signals,
        "status": "available" if count == 9 else "insufficient_data",
        "period": now.get("period"),
        "source": "Yahoo Finance annual statements" if annual else None,
    }
