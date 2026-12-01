"""Train and backtest 7- and 14-day inventory forecasts."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

import lightgbm as lgb
import numpy as np

from model.download import ROOT
from .dataset import FILES, FORECAST_DATA, REVISION
from .features import FEATURES, HORIZONS, build_features, database, holdout_series, load_history, training_rows


ARTIFACTS = ROOT / "artifacts" / "forecast"
FORMAT = 2
QUANTILES = {"p50": 0.5, "p90": 0.9}
INDEX_IN_STOCK_MEAN = FEATURES.index("in_stock_28_avg")
INDEX_WEEKLY_MEAN = FEATURES.index("sales_7_avg")


def anchor(matrix, horizon):
    return matrix[:, INDEX_IN_STOCK_MEAN].astype(np.float64) * horizon


def raw_predictions(models, matrix, horizon, threads):
    baseline = np.log1p(anchor(matrix, horizon))
    predictions = [
        np.maximum(np.expm1(baseline + models[key].predict(matrix, num_threads=threads)), 0)
        for key in QUANTILES
    ]
    median, upper = predictions
    return median, np.maximum(median, upper)


def adjust_predictions(median, upper, baseline_week, adjustment):
    weight = adjustment["median_model_weight"]
    median = weight * median + (1 - weight) * baseline_week
    upper = np.expm1(np.log1p(upper) + adjustment["p90_log_offset"])
    return median, np.maximum(upper, median)


def calibrate(target, median, upper, baseline_week):
    weight = min(np.linspace(0, 1, 21), key=lambda w: np.abs(target - (w * median + (1 - w) * baseline_week)).sum())
    residual = np.log1p(target) - np.log1p(upper)
    return {"median_model_weight": float(weight), "p90_log_offset": float(np.quantile(residual, 0.9, method="higher"))}


def predict(models, matrix, horizon, threads, adjustment):
    median, upper = raw_predictions(models, matrix, horizon, threads)
    return adjust_predictions(median, upper, matrix[:, INDEX_WEEKLY_MEAN] * horizon, adjustment)


def score(target, median, upper, baseline_week, baseline_in_stock):
    total = np.sum(target)
    error = target - median
    return {
        "median_wape": float(np.abs(error).sum() / total) if total else None,
        "repeat_last_week_wape": float(np.abs(target - baseline_week).sum() / total) if total else None,
        "in_stock_mean_wape": float(np.abs(target - baseline_in_stock).sum() / total) if total else None,
        "median_bias": float(-error.sum() / total) if total else None,
        "median_mae": float(np.abs(error).mean()),
        "p90_coverage": float(np.mean(target <= upper)),
        "p90_pinball_loss": float(np.mean(np.maximum(0.9 * (target - upper), -0.1 * (target - upper)))),
    }


def train_horizon(db, horizon, threads):
    matrix, target, folds = training_rows(db, horizon)
    train, validation, test = (folds == fold for fold in range(3))
    counts = {name: int(mask.sum()) for name, mask in zip(("training", "validation", "test"), (train, validation, test))}
    if min(counts.values()) == 0:
        raise ValueError(f"Horizon {horizon} has an empty fold. Supply more history with in-stock dates.")
    print(f"{horizon}-day label counts {counts}", flush=True)

    y = np.log1p(target) - np.log1p(anchor(matrix, horizon))
    training = lgb.Dataset(matrix[train], y[train], feature_name=list(FEATURES))
    valid = lgb.Dataset(matrix[validation], y[validation], reference=training)
    models = {}
    for key, quantile in QUANTILES.items():
        models[key] = lgb.train(
            {"objective": "quantile", "metric": "quantile", "alpha": quantile,
             "learning_rate": 0.08, "num_leaves": 23, "min_data_in_leaf": 180, "max_bin": 127,
             "num_threads": threads, "verbosity": -1, "seed": 42, "deterministic": True,
             "force_col_wise": True},
            training, num_boost_round=140, valid_sets=[valid], callbacks=[lgb.early_stopping(15, verbose=False)],
        )
        print(f"{horizon}-day {key} trained ({models[key].best_iteration} rounds)", flush=True)

    validation_features = matrix[validation]
    median, upper = raw_predictions(models, validation_features, horizon, threads)
    adjustment = calibrate(target[validation], median, upper, validation_features[:, INDEX_WEEKLY_MEAN] * horizon)
    holdout = matrix[test]
    median, upper = predict(models, holdout, horizon, threads, adjustment)
    statistics = score(target[test], median, upper,
                       holdout[:, INDEX_WEEKLY_MEAN] * horizon, anchor(holdout, horizon))
    statistics["examples"] = counts
    statistics["holdout_series_with_history"] = holdout_series(db, horizon)
    return models, statistics, adjustment


def write_json(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", delete=False) as file:
        pending = Path(file.name)
        try:
            with file:
                json.dump(content, file, indent=2, allow_nan=False)
                file.write("\n")
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def train(args):
    started = perf_counter()
    paths = [args.history] if args.history else [args.data_dir / name for name in FILES]
    with database(args.threads) as db:
        data = load_history(db, paths)
        if args.history:
            data.update(source="custom daily history", units="input sales units")
        else:
            data.update(source="FreshRetailNet-50K", revision=REVISION, units="normalized sales units")
        print(f"Loaded {data['rows']:,} daily observations from {data['first_date']} to {data['last_date']}", flush=True)
        build_features(db)
        weights, metrics, adjustments = {}, {}, {}
        for horizon in HORIZONS:
            models, stats, adjustment = train_horizon(db, horizon, args.threads)
            weights[str(horizon)] = {key: model.model_to_string() for key, model in models.items()}
            metrics[str(horizon)] = stats
            adjustments[str(horizon)] = adjustment

    report = {"format": FORMAT, "data": data, "metrics": metrics, "adjustments": adjustments,
              "seconds": round(perf_counter() - started, 1),
              "packages": {package: version(package) for package in ("duckdb", "lightgbm", "numpy")}}
    write_json(args.output_dir / "inventory-model.json", {**report, "features": FEATURES, "models": weights})
    write_json(args.output_dir / "inventory-metrics.json", report)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=FORECAST_DATA)
    parser.add_argument("--history", type=Path, help="Train on a daily history CSV or Parquet file")
    parser.add_argument("--output-dir", type=Path, default=ARTIFACTS)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    train(args)
