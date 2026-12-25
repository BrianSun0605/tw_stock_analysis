"""Runtime contract for the experimental 12-month revenue growth model."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Mapping

import numpy as np

from models.growth_features import (
    FEATURE_NAMES,
    extract_growth_features,
    feature_vector,
)


ARTIFACT_PATH = Path(__file__).resolve().parent / "artifacts" / "growth_revenue_v2.json"


def _reference_grade(prediction: float, probability: float) -> str:
    """Return a transparent educational tier, not a validated credit grade.

    The thresholds are stored with the model artifact and combine the model's
    expected 12-month revenue growth with its empirical positive-growth share.
    They remain available even while the stricter *formal* deployment gate is
    incomplete, because hiding a useful, clearly labelled reference tier does
    not improve the underlying evidence.
    """
    if prediction >= 0.15 and probability >= 0.80:
        return "A"
    if prediction >= 0.08 and probability >= 0.70:
        return "B"
    if prediction >= 0 and probability >= 0.58:
        return "C"
    if probability >= 0.42:
        return "D"
    if probability >= 0.30:
        return "E"
    return "F"


def unavailable(status: str, note: str) -> Dict[str, Any]:
    return {
        "rating": None,
        "reference_rating": None,
        "experimental_rating": None,
        "status": status,
        "target": "未來連續 12 個月營收成長",
        "prediction": None,
        "prediction_interval_80": None,
        "positive_growth_probability": None,
        "disclaimer": "本項為研究與教學參考，不構成投資建議或報酬保證。",
        "note": note,
    }


def validation_failures(artifact):
    """Re-evaluate gates from metrics. A single passed flag is insufficient."""
    metrics = artifact.get("test_metrics") or {}
    baseline = artifact.get("baseline_metrics") or {}
    checks = artifact["deployment_gate"].get("checks") or {}
    limits = {
        "sample_count": lambda: metrics["sample_count"] >= 1000,
        "mae_vs_best_baseline": lambda: (
            0
            <= metrics["mae"]
            <= 0.95
            * min(
                baseline["seasonal_naive_zero_growth_mae"],
                baseline["trailing_12m_growth_mae"],
            )
        ),
        "direction_accuracy": lambda: 0.55 <= metrics["direction_accuracy"] <= 1,
        "brier_score": lambda: 0 <= metrics["brier_score"] <= 0.24,
        "interval_80_coverage": lambda: 0.75 <= metrics["interval_80_coverage"] <= 0.85,
        "point_in_time_archive": lambda: (
            checks["point_in_time_archive"]["value"] is True
        ),
        "non_overlapping_labels": lambda: (
            checks["non_overlapping_labels"]["value"] is True
        ),
    }
    failed = []
    for name, rule in limits.items():
        try:
            ok = checks[name]["passed"] is True and rule()
        except (KeyError, TypeError, ValueError, IndexError):
            ok = False
        if not ok:
            failed.append(name)
    return failed


def assess_revenue_growth(
    records: List[Mapping[str, Any]],
    stock_info: Mapping[str, Any],
) -> Dict[str, Any]:
    asset_type = stock_info.get("asset_type") or (
        "etf" if stock_info.get("is_etf") else "stock"
    )
    if asset_type == "etf":
        return unavailable("not_applicable", "ETF 不套用公司營收成長模型。")
    if asset_type not in {"stock", "tdr"}:
        return unavailable(
            "specialized_product_model_pending",
            "ETN、REIT 與特別股不套用普通股公司營收模型；專用模型尚未完成。",
        )
    if not ARTIFACT_PATH.is_file():
        return unavailable("model_missing", "找不到已驗證的成長模型 artifact。")
    try:
        artifact = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
        if (
            not isinstance(artifact, dict)
            or artifact.get("features") != FEATURE_NAMES
            or artifact.get("history_months", 24) != 24
            or not isinstance(artifact.get("deployment_gate"), dict)
            or not all(
                k in artifact for k in ("model_version", "target", "test_metrics")
            )
        ):
            return unavailable("model_incompatible", "成長模型的特徵或版本無法核對。")
        mean = np.asarray(artifact["feature_mean"], dtype=float)
        std = np.asarray(artifact["feature_std"], dtype=float)
        coefficients = np.asarray(artifact["coefficients"], dtype=float)
        residuals = np.asarray(artifact["residual_quantiles"], dtype=float)
        intercept = float(artifact["intercept"])
        shrinkage = float(artifact.get("shrinkage", 1.0))
        calibration_offset = float(artifact.get("median_calibration_offset", 0.0))
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return unavailable("model_incompatible", "成長模型檔案或參數無法讀取。")
    try:
        ordered = sorted(
            records, key=lambda item: (int(item["year"]), int(item["month"]))
        )
        if any(not 1 <= int(item["month"]) <= 12 for item in ordered):
            return unavailable("insufficient_data", "月份超出有效範圍。")
    except (KeyError, ValueError, TypeError, OverflowError):
        return unavailable("insufficient_data", "營收年月無法核對。")
    required_history = 24
    if len(ordered) < required_history:
        return unavailable(
            "insufficient_data", f"至少需要連續 {required_history} 個月營收。"
        )
    window = ordered[-required_history:]
    if any(item.get("status") == "stale" for item in window):
        return unavailable("stale_inputs", "營收含過期快取，暫停估計。")
    periods = [int(item["year"]) * 12 + int(item["month"]) - 1 for item in window]
    if stock_info.get("price_date"):
        try:
            as_of = date.fromisoformat(str(stock_info["price_date"]))
        except ValueError:
            return unavailable("stale_inputs", "無法核對行情日期，暫停估計。")
        lag = as_of.year * 12 + as_of.month - 1 - periods[-1]
        if not 0 <= lag <= 2:
            return unavailable("stale_inputs", "營收月份與行情日期相距過遠或晚於行情。")
    if any(current - previous != 1 for previous, current in zip(periods, periods[1:])):
        return unavailable("insufficient_data", "最近 24 個月營收不連續。")
    try:
        values = [float(item["revenue"]) for item in window]
    except (KeyError, ValueError, TypeError, OverflowError):
        return unavailable("insufficient_data", "營收無法轉換為數值。")
    if any(value == 0 for value in values[:12]) or sum(values[-6:-3]) == 0:
        return unavailable("zero_base", "比較基期營收為零，無法計算有效成長率。")
    features = extract_growth_features(values)
    if features is None:
        return unavailable("insufficient_data", "營收資料包含負值或無法計算。")
    vector = feature_vector(features)
    if not (vector.shape == mean.shape == std.shape == coefficients.shape):
        return unavailable(
            "model_incompatible", "成長模型的特徵定義與 artifact 不一致。"
        )
    if (
        not np.isfinite([intercept, shrinkage, calibration_offset]).all()
        or not 0 <= shrinkage <= 1
        or any(not np.isfinite(a).all() for a in (mean, std, coefficients, residuals))
        or (std <= 0).any()
        or residuals.shape != (101,)
        or (np.diff(residuals) < 0).any()
    ):
        return unavailable("model_incompatible", "成長模型參數或殘差分布無法核對。")
    standardized = (vector - mean) / std
    raw_prediction = float(
        np.clip(
            intercept + standardized @ coefficients,
            -0.8,
            3.0,
        )
    )
    prediction = float(
        np.clip(raw_prediction * shrinkage + calibration_offset, -0.8, 3.0)
    )
    probability = float(np.mean(prediction + residuals > 0))
    low = float(np.clip(prediction + residuals[10], -0.8, 3.0))
    high = float(np.clip(prediction + residuals[90], -0.8, 3.0))
    in_distribution = bool(np.max(np.abs(standardized)) <= 4)
    failed_checks = validation_failures(artifact)
    gate_passed = (
        artifact["deployment_gate"].get("passed") is True and not failed_checks
    )
    formula = dict(artifact.get("formula") or {})
    formula.update(
        {
            "history_months": required_history,
            "intercept": float(artifact["intercept"]),
            "shrinkage": shrinkage,
            "median_calibration_offset": calibration_offset,
            "features": [
                {
                    "name": name,
                    "coefficient": float(coefficient),
                    "mean": float(center),
                    "std": float(scale),
                    "value": float(features[name]),
                }
                for name, coefficient, center, scale in zip(
                    artifact.get("features", []), coefficients, mean, std
                )
            ],
        }
    )
    reference_rating = _reference_grade(prediction, probability)
    source_names = sorted(
        {str(item.get("source") or "") for item in window if item.get("source")}
    )
    input_source = ", ".join(source_names) if source_names else "Revenue data"
    uses_fallback = any(str(item.get("status") or "") == "fallback" for item in window)
    eligible = (
        gate_passed
        and in_distribution
        and all(item.get("status") == "official" for item in window)
        and sum(values[-12:]) >= 120_000
        and int(window[-1]["month"]) in (3, 6, 9, 12)
    )
    return {
        # ``rating`` deliberately remains reserved for a future formal grade.
        # The product now shows this usable tier under its honest label rather
        # than blocking all output on a stricter research-deployment gate.
        "rating": reference_rating if eligible else None,
        "reference_rating": reference_rating,
        "experimental_rating": reference_rating,
        "rating_scheme": "revenue_growth_reference_tier_v1",
        "status": "validated" if eligible else "reference_estimate",
        "target": artifact["target"],
        "prediction": prediction,
        "prediction_pct": round(prediction * 100, 2),
        "prediction_interval_80": {
            "low": low,
            "high": high,
            "low_pct": round(low * 100, 2),
            "high_pct": round(high * 100, 2),
        },
        "positive_growth_probability": probability,
        "within_training_range": in_distribution,
        "observed_through": f"{window[-1]['year']}-{int(window[-1]['month']):02d}",
        "model_version": artifact["model_version"],
        "test_metrics": artifact["test_metrics"],
        "deployment_gate": {**artifact["deployment_gate"], "passed": gate_passed},
        "validation_failures": failed_checks,
        "baseline_mae": (artifact.get("baseline_metrics") or {}).get("best_mae"),
        "trailing_growth_pct": round(features["growth_12m_yoy"] * 100, 2),
        "feature_values": features,
        "formula": formula,
        "input_source": input_source,
        "input_uses_fallback": uses_fallback,
        "disclaimer": "本項為研究與教學參考，不構成投資建議或報酬保證。",
        "note": (
            "正式評級仍停用：未通過的部署門檻為 "
            + "、".join(failed_checks)
            + "。目前僅顯示可追溯公式的參考估計，不預測股價或投資報酬。"
            if not gate_passed
            else ""
        ),
    }
