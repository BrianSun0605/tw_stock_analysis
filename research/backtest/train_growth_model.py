#!/usr/bin/env python3
"""Train and time-test an inspectable 12-month revenue growth model."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from models.growth_features import FEATURE_NAMES, extract_growth_features, period_index  # noqa: E402


MODEL_VERSION = "growth_revenue_v3_candidate"
TARGET_DESCRIPTION = "未來連續 12 個月營收總和相對過去連續 12 個月營收總和的成長率"
HISTORY_MONTHS = 24


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_samples(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.duplicated(["stock_id", "year", "month"]).any():
        raise ValueError("Multiple vintages require an as-of panel before training")
    if not frame["month"].between(1, 12).all():
        raise ValueError("Invalid revenue month")
    records = []
    for stock_id, group in frame.groupby("stock_id", sort=True):
        values = {
            period_index(row.year, row.month): float(row.revenue_thousand)
            for row in group.itertuples(index=False)
        }
        markets = {
            period_index(row.year, row.month): row.market
            for row in group.itertuples(index=False)
        }
        for observed in sorted(values):
            month = observed % 12 + 1
            if month not in (3, 6, 9, 12):
                continue
            history_periods = list(range(observed - HISTORY_MONTHS + 1, observed + 1))
            future_periods = list(range(observed + 1, observed + 13))
            if not all(period in values for period in history_periods + future_periods):
                continue
            history = [values[period] for period in history_periods]
            future = np.asarray(
                [values[period] for period in future_periods], dtype=float
            )
            features = extract_growth_features(history)
            trailing_sum = float(np.sum(history[-12:]))
            future_sum = float(future.sum())
            if (
                features is None
                or trailing_sum < 120_000
                or not np.isfinite(future).all()
            ):
                continue
            target = future_sum / trailing_sum - 1
            year, observed_month = divmod(observed, 12)
            records.append(
                {
                    "stock_id": stock_id,
                    "market": markets[observed],
                    "observed_year": year,
                    "observed_month": observed_month + 1,
                    "observed_period": observed,
                    "target_growth": target,
                    **features,
                }
            )
    result = pd.DataFrame.from_records(records)
    if result.empty:
        raise RuntimeError("no model samples were created")
    return result


def fit_ridge(x: np.ndarray, y: np.ndarray, alpha: float) -> Tuple[float, np.ndarray]:
    design = np.column_stack([np.ones(len(x)), x])
    penalty = np.eye(design.shape[1])
    penalty[0, 0] = 0.0
    coefficients = np.linalg.solve(
        design.T @ design + alpha * penalty,
        design.T @ y,
    )
    return float(coefficients[0]), coefficients[1:]


def fit_robust_ridge(x, y, alpha):
    """Huber reweighting limits the influence of extreme training residuals."""
    design = np.column_stack((np.ones(len(x)), x))
    penalty = np.diag([0.0] + [float(alpha)] * x.shape[1])
    offset, slopes = fit_ridge(x, y, alpha)
    beta = np.r_[offset, slopes]
    for _ in range(20):
        residual = y - design @ beta
        scale = max(1e-6, 1.4826 * np.median(abs(residual - np.median(residual))))
        weights = np.minimum(1.0, 1.345 * scale / np.maximum(abs(residual), 1e-10))
        weighted = design.T * weights
        update = np.linalg.solve(weighted @ design + penalty, weighted @ y)
        if np.allclose(update, beta, rtol=1e-6, atol=1e-8):
            beta = update
            break
        beta = update
    return float(beta[0]), beta[1:]


def predict(x: np.ndarray, intercept: float, coefficients: np.ndarray) -> np.ndarray:
    return np.clip(intercept + x @ coefficients, -0.8, 3.0)


def calibrate_for_mae(
    raw_prediction: np.ndarray,
    actual: np.ndarray,
    shrinkage: float,
) -> Tuple[np.ndarray, float]:
    """Shrink to the no-growth prior and fit a validation-only median offset.

    The target is evaluated with MAE, whose optimal central estimate is a
    conditional median rather than a conditional mean.  Ridge regression is
    intentionally retained for a small, inspectable formula; this final
    calibration counteracts its squared-error bias without looking at the
    held-out test year.  ``shrinkage`` is constrained to [0, 1], so it can
    only reduce an unstable forecast's distance from the no-growth prior.
    """
    provisional = np.asarray(raw_prediction, dtype=float) * float(shrinkage)
    offset = float(np.median(np.asarray(actual, dtype=float) - provisional))
    return np.clip(provisional + offset, -0.8, 3.0), offset


def positive_probabilities(
    predictions: np.ndarray, residuals: np.ndarray
) -> np.ndarray:
    return np.asarray([float(np.mean(value + residuals > 0)) for value in predictions])


def regression_metrics(y: np.ndarray, predictions: np.ndarray) -> Dict:
    error = predictions - y
    return {
        "mae": float(np.mean(np.abs(error))),
        "median_absolute_error": float(np.median(np.abs(error))),
        "rmse": float(np.sqrt(np.mean(error**2))),
    }


def classification_metrics(
    y: np.ndarray, predictions: np.ndarray, probabilities: np.ndarray
) -> Dict:
    actual = y > 0
    predicted = predictions > 0
    true_positive = int(np.sum(actual & predicted))
    false_positive = int(np.sum(~actual & predicted))
    false_negative = int(np.sum(actual & ~predicted))
    precision = (
        true_positive / (true_positive + false_positive)
        if true_positive + false_positive
        else 0.0
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if true_positive + false_negative
        else 0.0
    )
    return {
        "direction_accuracy": float(np.mean(actual == predicted)),
        "positive_precision": float(precision),
        "positive_recall": float(recall),
        "brier_score": float(np.mean((probabilities - actual.astype(float)) ** 2)),
    }


def atomic_json(path: Path, payload: Dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".model-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def write_model_card(path: Path, artifact: Dict) -> None:
    metrics = artifact["test_metrics"]
    baseline = artifact["baseline_metrics"]
    gates = artifact["deployment_gate"]
    lines = [
        "# Revenue Growth v3 Candidate",
        "",
        "## 白話結論",
        "",
        f"- 目標：{TARGET_DESCRIPTION}。",
        f"- 測試期間：{artifact['splits']['test']}，共 {metrics['sample_count']:,} 筆。",
        f"- 模型 MAE：{metrics['mae']:.3f}；最佳基準 MAE：{baseline['best_mae']:.3f}。",
        f"- 驗證期選出的公式：{artifact['validation_selection']['candidate_family']}；"
        f"候選數 {artifact['validation_selection']['candidate_count']}，"
        f"驗證 MAE {artifact['validation_selection']['validation_mae']:.3f}。",
        f"- 方向命中率：{metrics['direction_accuracy']:.3f}；正成長 precision／recall：{metrics['positive_precision']:.3f}／{metrics['positive_recall']:.3f}。",
        f"- Brier score：{metrics['brier_score']:.3f}；80% 預測區間覆蓋率：{metrics['interval_80_coverage']:.3f}。",
        f"- 部署門檻：{'通過' if gates['passed'] else '未通過'}。",
        "",
        "## 資料與切分",
        "",
        "- 資料：公開資訊觀測站上市／上櫃公司每月營收官方歷史封存 HTML。",
        "- 適用範圍：上市／上櫃公司與 TDR；ETF 不適用。",
        "- 比較基準：零成長季節性基準與最近 12 個月成長率延續基準，取 MAE 較佳者。",
        "- 更新頻率：官方月營收公布後可更新個股估計；模型本身至少每年重訓並重新通過部署門檻。",
        f"- 資料 SHA-256：{artifact['training_data_sha256']}。",
        f"- 訓練：{artifact['splits']['train']}。",
        f"- 調參：{artifact['splits']['validation']}。",
        f"- 最後測試：{artifact['splits']['test']}。",
        "- 只使用觀測日以前 24 個月營收；target 使用其後 12 個月。",
        "- 訓練 target 最晚結束於 2021-12，驗證結果最晚於 2023-12 結束。",
        f"- 母體涵蓋：來源 {artifact['population_coverage']['source_issuer_count']:,} 家、"
        f"合格 {artifact['population_coverage']['eligible_issuer_count']:,} 家、"
        f"測試 {artifact['population_coverage']['test_issuer_count']:,} 家上市／上櫃公司。",
        "",
        "## 公式與選擇方法",
        "",
        "```text",
        artifact["formula"]["raw_equation"],
        artifact["formula"]["prediction_equation"],
        "```",
        "",
        "- 特徵：近 3／6／12 個月營收年增率、成長加速度、近 3 個月動能、月年增率波動度、對數營收趨勢年化、季節性變異與近 12 個月營收規模 log10。",
        "- 候選：一般及 Huber 加權迴歸各五種懲罰搭配 0 到 1、每 0.05 一格的收縮係數；中位殘差校正只用驗證期，因 MAE 的最佳中心估計是中位數。",
        "- 2024 測試期不參與候選選擇或校正。正式評級門檻未通過前，字母結果只能是實驗參考。",
        "- 未來若通過全部門檻，A–F 規則依 artifact 內的 prediction 與 positive_growth_probability 門檻執行；未通過時不產生正式評級。",
        "",
        "## 事先門檻",
        "",
    ]
    for name, item in gates["checks"].items():
        mark = "通過" if item["passed"] else "未通過"
        lines.append(f"- {mark} {name}：{item['value']}（門檻 {item['threshold']}）")
    lines.extend(
        [
            "",
            "## 重要限制",
            "",
            "- 官方封存檔是本次下載時的修訂後版本，不是各月份當時保存的不可變快照；point-in-time 完整性未通過。",
            "- 只用營收歷史，無法預知併購、處分、停產、匯率突變、法規與一次性訂單。",
            "- 預測值限制在 −80% 至 300%，實際成長超出此範圍仍納入誤差統計。",
            "- 本模型預測公司營收，不預測股價報酬，也未納入交易成本。",
            "- ETF 不適用；金融公司財務安全另用專用模型。",
            "- 取得真正 point-in-time 資料及更多滾動樣本外年份前，只能標示為實驗性模型。",
            "- 公式採固定候選集，僅以 2022 驗證期選擇；2024 測試期不參與選擇或校準。",
            "- 本項僅供研究與教學參考，不構成投資建議或報酬保證。",
            "",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def time_splits(samples):
    """Every 12-month label must be observable before the next cohort starts."""
    origin = samples.observed_period
    train_set = samples[origin <= period_index(2020, 12)]
    validation_set = samples[
        origin.between(period_index(2022, 1), period_index(2022, 12))
    ]
    test_set = samples[origin.between(period_index(2024, 1), period_index(2024, 12))]
    for past, future in ((train_set, validation_set), (validation_set, test_set)):
        if past.observed_period.max() + 12 >= future.observed_period.min():
            raise ValueError("Overlapping forecast labels")
    return train_set, validation_set, test_set


def train(data_path: Path) -> Dict:
    frame = pd.read_csv(data_path, dtype={"stock_id": str})
    samples = build_samples(frame)
    train_set, validation_set, test_set = time_splits(samples)
    if min(len(train_set), len(validation_set), len(test_set)) < 500:
        raise RuntimeError(
            f"insufficient time split: train={len(train_set)}, "
            f"validation={len(validation_set)}, test={len(test_set)}"
        )

    x_train_raw = train_set[FEATURE_NAMES].to_numpy(float)
    mean = x_train_raw.mean(axis=0)
    std = x_train_raw.std(axis=0)
    std[std < 1e-9] = 1.0

    def standardize(values):
        return (values - mean) / std

    x_train = standardize(x_train_raw)
    x_validation = standardize(validation_set[FEATURE_NAMES].to_numpy(float))
    x_test = standardize(test_set[FEATURE_NAMES].to_numpy(float))
    y_train = train_set.target_growth.to_numpy(float)
    y_validation = validation_set.target_growth.to_numpy(float)
    y_test = test_set.target_growth.to_numpy(float)

    # Predeclare both estimators. Never select on holdout MAE.
    candidates = []
    families = (("ridge", fit_ridge), ("Huber ridge", fit_robust_ridge))
    for family, fit, alpha in (
        (name, solver, a)
        for name, solver in families
        for a in (0.1, 1.0, 10.0, 100.0, 1000.0)
    ):
        intercept, coefficients = fit(x_train, y_train, alpha)
        raw_validation_prediction = predict(x_validation, intercept, coefficients)
        for shrinkage in np.linspace(0.0, 1.0, 21):
            validation_prediction, offset = calibrate_for_mae(
                raw_validation_prediction, y_validation, float(shrinkage)
            )
            candidates.append(
                {
                    "validation_mae": float(
                        np.mean(np.abs(validation_prediction - y_validation))
                    ),
                    "family": family,
                    "alpha": float(alpha),
                    "shrinkage": float(shrinkage),
                    "median_calibration_offset": float(offset),
                    "intercept": float(intercept),
                    "coefficients": coefficients,
                    "validation_prediction": validation_prediction,
                }
            )
    selected = min(candidates, key=lambda item: item["validation_mae"])
    alpha = selected["alpha"]
    shrinkage = selected["shrinkage"]
    offset = selected["median_calibration_offset"]
    intercept = selected["intercept"]
    coefficients = selected["coefficients"]
    validation_prediction = selected["validation_prediction"]
    residuals = y_validation - validation_prediction
    raw_test_prediction = predict(x_test, intercept, coefficients)
    test_prediction = np.clip(raw_test_prediction * shrinkage + offset, -0.8, 3.0)
    # Validate exactly the same quantile grid and clipping used at runtime.
    grid = np.quantile(residuals, np.linspace(0, 1, 101))
    test_probabilities = positive_probabilities(test_prediction, grid)
    metrics = {
        "sample_count": int(len(test_set)),
        **regression_metrics(y_test, test_prediction),
        **classification_metrics(y_test, test_prediction, test_probabilities),
    }
    low_residual, high_residual = grid[10], grid[90]
    metrics["interval_80_coverage"] = float(
        np.mean(
            (y_test >= np.clip(test_prediction + low_residual, -0.8, 3.0))
            & (y_test <= np.clip(test_prediction + high_residual, -0.8, 3.0))
        )
    )

    zero_mae = regression_metrics(y_test, np.zeros_like(y_test))["mae"]
    trailing_mae = regression_metrics(
        y_test, test_set["growth_12m_yoy"].to_numpy(float)
    )["mae"]
    best_baseline_mae = min(zero_mae, trailing_mae)
    baseline = {
        "seasonal_naive_zero_growth_mae": zero_mae,
        "trailing_12m_growth_mae": trailing_mae,
        "best_mae": best_baseline_mae,
    }
    checks = {
        "sample_count": {
            "value": int(len(test_set)),
            "threshold": ">= 1,000",
            "passed": len(test_set) >= 1000,
        },
        "mae_vs_best_baseline": {
            "value": round(metrics["mae"], 4),
            "threshold": f"<= {best_baseline_mae * 0.95:.4f} (beat by 5%)",
            "passed": metrics["mae"] <= best_baseline_mae * 0.95,
        },
        "direction_accuracy": {
            "value": round(metrics["direction_accuracy"], 4),
            "threshold": ">= 0.55",
            "passed": metrics["direction_accuracy"] >= 0.55,
        },
        "brier_score": {
            "value": round(metrics["brier_score"], 4),
            "threshold": "<= 0.24",
            "passed": metrics["brier_score"] <= 0.24,
        },
        "interval_80_coverage": {
            "value": round(metrics["interval_80_coverage"], 4),
            "threshold": "0.75 to 0.85",
            "passed": 0.75 <= metrics["interval_80_coverage"] <= 0.85,
        },
        "non_overlapping_labels": {
            "value": True,
            "threshold": "all labels mature before the next split",
            "passed": True,
        },
        "point_in_time_archive": {
            "value": False,
            "threshold": "must be true",
            "passed": False,
        },
    }
    market_counts = {
        str(market): int(count)
        for market, count in test_set.groupby("market")["stock_id"].nunique().items()
    }
    population = {
        "source_record_count": int(len(frame)),
        "source_issuer_count": int(frame["stock_id"].nunique()),
        "eligible_issuer_count": int(samples["stock_id"].nunique()),
        "test_issuer_count": int(test_set["stock_id"].nunique()),
        "test_issuer_count_by_market": market_counts,
        "test_sample_count": int(len(test_set)),
        "coverage_note": (
            "All issuers with 24 consecutive reported months, a positive trailing "
            "revenue base, and a complete future target are included; this is not "
            "a single-security or single-industry backtest."
        ),
    }
    return {
        "schema_version": 2,
        "model_version": MODEL_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "target": TARGET_DESCRIPTION,
        "applicable_assets": ["stock", "tdr"],
        "not_applicable_assets": ["etf"],
        "status": "experimental",
        "update_frequency": {
            "inference": "after official monthly revenue release",
            "retrain": "at least annually with a fresh deployment gate",
        },
        "benchmark": "best MAE of zero-growth and trailing-12-month-growth baselines",
        "features": FEATURE_NAMES,
        "history_months": HISTORY_MONTHS,
        "feature_mean": mean.tolist(),
        "feature_std": std.tolist(),
        "intercept": intercept,
        "coefficients": coefficients.tolist(),
        "alpha": alpha,
        "shrinkage": shrinkage,
        "median_calibration_offset": offset,
        "validation_selection": {
            "candidate_family": selected["family"]
            + " + shrinkage + median calibration",
            "candidate_count": int(len(candidates)),
            "validation_mae": float(selected["validation_mae"]),
            "selection_period": "observed 2022-01 to 2022-12 only",
        },
        "formula": {
            "type": "ridge_shrink_median_v1",
            "raw_equation": "raw = clip(-0.80, 3.00, intercept + sum(coefficient_i * ((feature_i - mean_i) / std_i)))",
            "prediction_equation": "prediction = clip(-0.80, 3.00, shrinkage * raw + median_calibration_offset)",
            "units": "decimal growth rate; 0.10 means +10% next-12-month revenue growth",
            "grade_rule": {
                "A": "prediction >= 0.15 and positive_growth_probability >= 0.80",
                "B": "prediction >= 0.08 and positive_growth_probability >= 0.70",
                "C": "prediction >= 0.00 and positive_growth_probability >= 0.58",
                "D": "positive_growth_probability >= 0.42",
                "E": "positive_growth_probability >= 0.30",
                "F": "otherwise",
            },
        },
        "residual_quantiles": [
            float(value) for value in np.quantile(residuals, np.linspace(0, 1, 101))
        ],
        "training_data_sha256": file_sha256(data_path),
        "source_url_pattern": (
            "https://mopsov.twse.com.tw/nas/t21/{sii|otc}/"
            "t21sc03_{roc_year}_{month}_0.html"
        ),
        "splits": {
            "train": "observed <= 2020-12; targets end <= 2021-12",
            "validation": "observed 2022-01 to 2022-12",
            "test": "observed 2024-01 to 2024-12; targets end <= 2025-12",
        },
        "split_sample_counts": {
            "train": int(len(train_set)),
            "validation": int(len(validation_set)),
            "test": int(len(test_set)),
        },
        "population_coverage": population,
        "test_metrics": metrics,
        "baseline_metrics": baseline,
        "deployment_gate": {
            "passed": all(item["passed"] for item in checks.values()),
            "checks": checks,
        },
        "limitations": [
            "official archive is revision-latest, not immutable point-in-time data",
            "revenue-only model cannot anticipate structural corporate events",
            "predictions are clipped but extreme outcomes remain in evaluation",
            "does not predict stock returns",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--data",
        type=Path,
        default=ROOT / "research" / "data" / "official_monthly_revenue.csv.gz",
    )
    parser.add_argument(
        "--artifact",
        type=Path,
        default=ROOT / "models" / "artifacts" / f"{MODEL_VERSION}.json",
    )
    parser.add_argument(
        "--model-card",
        type=Path,
        default=ROOT / "research" / "model_cards" / f"{MODEL_VERSION}.md",
    )
    args = parser.parse_args(argv)
    active = ROOT / "models" / "artifacts" / "growth_revenue_v2.json"
    if args.artifact.resolve() == active.resolve():
        parser.error("Research output cannot replace the active model")
    artifact = train(args.data)
    atomic_json(args.artifact, artifact)
    write_model_card(args.model_card, artifact)
    metrics = artifact["test_metrics"]
    print(
        json.dumps(
            {
                "gate_passed": artifact["deployment_gate"]["passed"],
                "samples": metrics["sample_count"],
                "mae": metrics["mae"],
                "direction_accuracy": metrics["direction_accuracy"],
                "brier_score": metrics["brier_score"],
                "interval_80_coverage": metrics["interval_80_coverage"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
