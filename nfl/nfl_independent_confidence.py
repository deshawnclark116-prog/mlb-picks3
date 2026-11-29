"""Historical probability of finishing CLOSE to the independent NFL model's OWN projection.

P(|actual - model_prediction| <= tolerance | player participates).
No sportsbook line, no over/under probability, and NOT forward-calibrated
for the current 2026 season. Fits ONLY on 2019-2024 seasons and measures
out-of-sample closeness on the held-out 2025 season before live deployment.
"""
from __future__ import annotations

import collections
import json
import math
from pathlib import Path
from typing import Any

from nfl.features import MARKETS, build_historical_state_and_dataset
from nfl.gbdt import FastQuantileGBDT

SCHEMA = "NFL_INDEPENDENT_PREDICTION_ACCURACY_VALIDATION_2025_V1"
MODEL_HEAD = "nfl-independent-direct-l1-gbdt-v1"
WINDOWS = {
    "rushing_yards": 10.0,
    "receiving_yards": 10.0,
    "receptions": 1.0,
    "passing_yards": 25.0,
}
PREDICTED_MEDIAN_BINS = {
    "rushing_yards": (15.0, 35.0, 60.0),
    "receiving_yards": (15.0, 35.0, 55.0),
    "receptions": (1.5, 3.0, 5.0),
    "passing_yards": (180.0, 225.0, 260.0),
}
TRAIN_THROUGH = "2024-season"
VALID_FROM = "2025-09-01"
VALID_THROUGH = "2026-01-10"
SHRINKAGE_N = 80.0
MIN_TRAIN = {
    "rushing_yards": 150,
    "receiving_yards": 200,
    "receptions": 200,
    "passing_yards": 100,
}
MIN_VALID = {
    "rushing_yards": 50,
    "receiving_yards": 80,
    "receptions": 80,
    "passing_yards": 40,
}


def median_bin(market: str, prediction: float) -> int:
    if market not in WINDOWS or not math.isfinite(prediction) or prediction < 0:
        raise ValueError("NFL_INDEPENDENT_INVALID_PREDICTED_MEDIAN")
    return sum(prediction >= edge for edge in PREDICTED_MEDIAN_BINS[market])


def fit_gbdt_for_market(market: str, train_rows: list[dict[str, Any]]) -> FastQuantileGBDT:
    min_leaf = 30 if market == "passing_yards" else 50
    X = [r["features"] for r in train_rows]
    y = [r["actual"] for r in train_rows]
    return FastQuantileGBDT(
        n_trees=95,
        lr=0.055,
        max_depth=3,
        min_leaf=min_leaf,
        n_bins=16,
        tau=0.5,
        subsample=0.70,
        seed=42,
    ).fit(X, y)


def build_accuracy_calibration(
    games_path: str | Path,
    stats_paths: list[str | Path],
    snap_paths: list[str | Path],
    inj_paths: list[str | Path],
) -> dict[str, Any]:
    rows_by_market, _ = build_historical_state_and_dataset(
        games_path,
        stats_paths,
        snap_paths,
        inj_paths,
        max_season=2025,
    )
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "model_head": MODEL_HEAD,
        "trained_through": TRAIN_THROUGH,
        "validation_from": VALID_FROM,
        "validation_through": VALID_THROUGH,
        "fixed_error_window": WINDOWS,
        "prediction_bin_boundaries": {k: list(v) for k, v in PREDICTED_MEDIAN_BINS.items()},
        "conditional_on_actually_playing": True,
        "not_an_over_under_probability": True,
        "not_a_bookmaker_line": True,
        "prospectively_calibrated_2026": False,
        "eligible_for_official_bets": False,
        "markets": {},
    }

    for market in MARKETS:
        rows = rows_by_market[market]
        train = [r for r in rows if r["season"] <= 2024]
        valid = [r for r in rows if r["season"] == 2025]
        if len(train) < MIN_TRAIN[market] or len(valid) < MIN_VALID[market]:
            raise ValueError(f"NFL_INDEPENDENT_INSUFFICIENT_VALIDATION_{market}")

        model = fit_gbdt_for_market(market, train)
        preds = model.predict([r["features"] for r in valid])

        hist: dict[int, list[int]] = collections.defaultdict(lambda: [0, 0])
        overall_success = 0
        abs_err_sum = 0.0
        baseline_err_sum = 0.0
        over_thr_count = 0
        baseline_over_count = 0
        tol = WINDOWS[market]

        for r, pred in zip(valid, preds):
            actual = float(r["actual"])
            base = float(r["baseline"])
            if not math.isfinite(pred) or not math.isfinite(actual):
                raise ValueError("NFL_INDEPENDENT_BAD_VALIDATION_OUTCOME")
            k = median_bin(market, pred)
            hit = 1 if abs(actual - pred) <= tol else 0
            hist[k][0] += hit
            hist[k][1] += 1
            overall_success += hit
            abs_err_sum += abs(actual - pred)
            baseline_err_sum += abs(actual - base)
            if pred - actual >= tol:
                over_thr_count += 1
            if base - actual >= tol:
                baseline_over_count += 1

        overall_n = len(valid)
        global_rate = overall_success / overall_n
        cells: dict[str, Any] = {}
        for i in range(4):
            own_success, own_n = hist[i]
            success, n = own_success, own_n
            pool = "ORIGINAL_PREDICTION_RANGE"
            if n < 30:
                adjacent = i - 1 if i > 0 else i + 1
                success += hist[adjacent][0]
                n += hist[adjacent][1]
                pool = "ADJACENT_PREDICTED_MEDIAN_POOL_LOW_N"
            if n < 30:
                success, n = overall_success, overall_n
                pool = "WHOLE_MARKET_POOL_LOW_N"
            if n < 30:
                raise ValueError("NFL_INDEPENDENT_NOT_ENOUGH_POOLED_CALIBRATION")
            rate = (success + SHRINKAGE_N * global_rate) / (n + SHRINKAGE_N)
            cells[str(i)] = {
                "n": n,
                "within_window_count": success,
                "original_predicted_median_bin_n": own_n,
                "calibration_pool": pool,
                "conditional_accuracy_estimate": round(rate, 6),
            }

        result["markets"][market] = {
            "training_player_games": len(train),
            "validation_player_games": overall_n,
            "validation_within_window": overall_success,
            "played_player_overall_accuracy_rate": round(global_rate, 6),
            "validation_mae": round(abs_err_sum / overall_n, 4),
            "baseline_recent3_mae": round(baseline_err_sum / overall_n, 4),
            "validation_overproject_rate": round(over_thr_count / overall_n, 4),
            "baseline_overproject_rate": round(baseline_over_count / overall_n, 4),
            "confidence_by_projected_median_bin": cells,
        }

    return result


def confidence_from_calibration(doc: dict[str, Any], market: str, projected_median: float) -> dict[str, Any]:
    if (
        doc.get("schema") != SCHEMA
        or doc.get("model_head") != MODEL_HEAD
        or doc.get("prospectively_calibrated_2026") is not False
        or doc.get("eligible_for_official_bets") is not False
        or doc.get("conditional_on_actually_playing") is not True
        or doc.get("not_an_over_under_probability") is not True
        or doc.get("trained_through") != TRAIN_THROUGH
        or doc.get("validation_from") != VALID_FROM
        or doc.get("validation_through") != VALID_THROUGH
        or doc.get("fixed_error_window") != WINDOWS
        or doc.get("prediction_bin_boundaries") != {k: list(v) for k, v in PREDICTED_MEDIAN_BINS.items()}
    ):
        raise ValueError("NFL_INDEPENDENT_INVALID_ACCURACY_CALIBRATION")

    k = str(median_bin(market, projected_median))
    row = doc["markets"][market]
    cell = row["confidence_by_projected_median_bin"][k]
    n, p = cell["n"], cell["conditional_accuracy_estimate"]
    if (
        not isinstance(n, int)
        or n < 30
        or not isinstance(p, (float, int))
        or not (0.0 <= p <= 1.0)
        or row["validation_player_games"] < MIN_VALID[market]
    ):
        raise ValueError("NFL_INDEPENDENT_UNSUPPORTED_ACCURACY_PERCENT")

    return {
        "probability_within_window_if_plays": round(float(p), 4),
        "window_plus_or_minus": WINDOWS[market],
        "historical_validation_n_in_bin": n,
        "calibration_pool": cell.get("calibration_pool", "ORIGINAL_PREDICTION_RANGE"),
        "original_bin_n": cell.get("original_predicted_median_bin_n", n),
        "metric": "PROB_ACTUAL_WITHIN_ERROR_WINDOW_OF_OWN_MODEL_PROJECTION",
        "calibration_source": SCHEMA,
        "not_over_under_probability": True,
        "current_season_calibration_verified": False,
    }


def read_or_build_calibration(
    path: str | Path,
    games_path: str | Path,
    stats_paths: list[str | Path],
    snap_paths: list[str | Path],
    inj_paths: list[str | Path],
    *,
    save: bool = False,
) -> dict[str, Any]:
    file = Path(path)
    if file.is_file():
        doc = json.loads(file.read_text(encoding="utf-8"))
        for market in WINDOWS:
            confidence_from_calibration(doc, market, 20.0)
        return doc
    doc = build_accuracy_calibration(games_path, stats_paths, snap_paths, inj_paths)
    if save:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc
