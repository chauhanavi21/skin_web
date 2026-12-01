"""Load the inventory model and export forecasts and a local dashboard."""

import argparse
import csv
from datetime import date
import json
from pathlib import Path

import lightgbm as lgb

from .dataset import FILES, FORECAST_DATA
from .features import FEATURES, HORIZONS, build_features, database, latest_rows, load_history
from .train import ARTIFACTS, FORMAT, predict


def spreadsheet_text(value):
    return f"'{value}" if value.lstrip().startswith(("=", "+", "-", "@")) else value


def export(args):
    artifact = json.loads(args.model.read_text(encoding="utf-8"))
    if artifact["format"] != FORMAT or tuple(artifact["features"]) != FEATURES:
        raise ValueError("Incompatible inventory model. Train it with this version of the pipeline.")

    paths = [args.history] if args.history else [args.data_dir / name for name in FILES]
    with database(args.threads) as db:
        history = load_history(db, paths, as_of=args.as_of)
        build_features(db)
        matrix, store, product, origins = latest_rows(db)
        series_count = db.execute("SELECT count(*) FROM (SELECT DISTINCT store_id, product_id FROM history)").fetchone()[0]
    if not len(store):
        raise ValueError("No series has 28 consecutive days of history with at least seven in-stock days")

    predictions = []
    headers = ["store_id", "product_id", "history_through"]
    for horizon in HORIZONS:
        models = {key: lgb.Booster(model_str=value) for key, value in artifact["models"][str(horizon)].items()}
        predictions.extend(predict(models, matrix, horizon, args.threads, artifact["adjustments"][str(horizon)]))
        headers.extend((f"p50_{horizon}d", f"p90_{horizon}d"))
    rows = [[sid, pid, origin, *(round(float(value), 6) for value in values)]
            for sid, pid, origin, *values in zip(store, product, origins, *predictions)]

    args.output_dir.mkdir(parents=True, exist_ok=True)
    with (args.output_dir / "inventory-forecast.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows([spreadsheet_text(sid), spreadsheet_text(pid), origin, *values]
                         for sid, pid, origin, *values in rows)

    data = {
        "training": artifact["data"], "metrics": artifact["metrics"], "history": history,
        "series_count": series_count, "rows": rows,
    }
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    (args.output_dir / "inventory-dashboard.html").write_text(template.replace("@@FORECAST_DATA@@", payload), encoding="utf-8")
    print(f"Exported {len(rows):,} of {series_count:,} store-product forecasts to {args.output_dir.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=ARTIFACTS / "inventory-model.json")
    parser.add_argument("--data-dir", type=Path, default=FORECAST_DATA)
    parser.add_argument("--history", type=Path, help="Daily history CSV or Parquet file in the model's training units")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Use only observations through this date (YYYY-MM-DD)")
    parser.add_argument("--output-dir", type=Path, default=ARTIFACTS)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    export(args)
