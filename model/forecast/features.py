"""Build time-ordered features and in-stock labels from daily sales history."""

from contextlib import contextmanager
from tempfile import TemporaryDirectory

import duckdb
import numpy as np


FEATURES = (
    "current_sales", "sales_7_avg", "sales_28_avg", "sales_28_std",
    "in_stock_7_avg", "in_stock_14_avg", "in_stock_28_avg",
    "prior_in_stock_7_avg", "prior_in_stock_14_avg",
    "available_days_7", "available_days_28", "stockout_hours_7_avg",
)
FEATURE_COLUMNS = ", ".join(FEATURES)
HORIZONS = (7, 14)


@contextmanager
def database(threads):
    with TemporaryDirectory(prefix="bloom-forecast-") as temp:
        with duckdb.connect(config={"threads": str(threads), "memory_limit": "5GB", "temp_directory": temp}) as db:
            yield db


def load_history(db, paths, *, as_of=None):
    if len(paths) == 1 and paths[0].suffix.lower() == ".csv":
        reader = "read_csv(?, types={'store_id': 'VARCHAR', 'product_id': 'VARCHAR'})"
        source = str(paths[0])
    elif all(path.suffix.lower() == ".parquet" for path in paths):
        reader = "read_parquet(?)"
        source = [str(path) for path in paths]
    else:
        raise ValueError("Provide one daily history CSV or daily history Parquet files")

    db.execute(f"""
        CREATE TEMP TABLE history AS
        SELECT store_id::VARCHAR AS store_id, product_id::VARCHAR AS product_id,
               dt::DATE AS dt, sale_amount::DOUBLE AS sale_amount,
               stock_hour6_22_cnt::DOUBLE AS stockout_hours
        FROM {reader}
        WHERE (?::DATE IS NULL OR dt::DATE <= ?::DATE)
    """, [source, as_of, as_of])
    bad_row = db.execute("""
        SELECT 1 FROM history
        WHERE coalesce(trim(store_id), '') = '' OR coalesce(trim(product_id), '') = '' OR dt IS NULL
           OR sale_amount IS NULL OR NOT isfinite(sale_amount) OR sale_amount < 0
           OR stockout_hours IS NULL OR NOT (stockout_hours BETWEEN 0 AND 24)
        LIMIT 1
    """).fetchone()
    if bad_row:
        raise ValueError("History requires IDs, a date, finite nonnegative sales, and stockout hours between 0 and 24")
    duplicate = db.execute("""
        SELECT 1 FROM history GROUP BY store_id, product_id, dt HAVING count(*) > 1 LIMIT 1
    """).fetchone()
    if duplicate:
        raise ValueError("History must contain at most one row per store, product, and day")
    rows, first, last = db.execute("SELECT count(*), min(dt), max(dt) FROM history").fetchone()
    if not rows:
        raise ValueError("History has no observations at the requested date")
    return {"rows": rows, "first_date": first.isoformat(), "last_date": last.isoformat()}


def build_features(db):
    db.execute("""
        CREATE TEMP TABLE features AS
        SELECT store_id, product_id, dt,
               max(dt) OVER (PARTITION BY store_id, product_id) AS last_dt,
               sale_amount::REAL AS current_sales,
               avg(sale_amount) OVER week AS sales_7_avg,
               avg(sale_amount) OVER four_weeks AS sales_28_avg,
               stddev_pop(sale_amount) OVER four_weeks AS sales_28_std,
               avg(sale_amount) FILTER (WHERE stockout_hours = 0) OVER week AS in_stock_7_avg,
               avg(sale_amount) FILTER (WHERE stockout_hours = 0) OVER two_weeks AS in_stock_14_avg,
               avg(sale_amount) FILTER (WHERE stockout_hours = 0) OVER four_weeks AS in_stock_28_avg,
               avg(sale_amount) FILTER (WHERE stockout_hours = 0) OVER prior_week AS prior_in_stock_7_avg,
               avg(sale_amount) FILTER (WHERE stockout_hours = 0) OVER prior_two_weeks AS prior_in_stock_14_avg,
               count(*) FILTER (WHERE stockout_hours = 0) OVER week AS available_days_7,
               count(*) FILTER (WHERE stockout_hours = 0) OVER four_weeks AS available_days_28,
               avg(stockout_hours) OVER week AS stockout_hours_7_avg
        FROM history
        WINDOW series AS (PARTITION BY store_id, product_id ORDER BY dt),
               week AS (series ROWS BETWEEN 6 PRECEDING AND CURRENT ROW),
               two_weeks AS (series ROWS BETWEEN 13 PRECEDING AND CURRENT ROW),
               four_weeks AS (series ROWS BETWEEN 27 PRECEDING AND CURRENT ROW),
               prior_week AS (series ROWS BETWEEN 13 PRECEDING AND 7 PRECEDING),
               prior_two_weeks AS (series ROWS BETWEEN 27 PRECEDING AND 14 PRECEDING)
        QUALIFY lag(dt, 27) OVER series = dt - 27 AND available_days_28 >= 7
    """)


def training_rows(db, horizon):
    if horizon not in HORIZONS:
        raise ValueError(f"Unsupported horizon {horizon}")
    data = db.execute(f"""
        WITH labels AS (
            SELECT store_id, product_id, dt,
                   sum(sale_amount) OVER future AS target,
                   last_value(dt) OVER future AS target_end,
                   count(*) OVER future AS target_days,
                   max(stockout_hours) OVER future AS stockout_hours
            FROM history
            WINDOW future AS (PARTITION BY store_id, product_id ORDER BY dt
                              ROWS BETWEEN 1 FOLLOWING AND {horizon} FOLLOWING)
        ),
        examples AS (
            SELECT features.store_id, features.product_id, {FEATURE_COLUMNS}, target, target_end, target_days,
                   labels.stockout_hours, features.dt,
                   date_diff('day', features.dt, last_dt) AS days_to_end
            FROM features JOIN labels USING (store_id, product_id, dt)
            WHERE days_to_end IN ({horizon}, {2 * horizon}) OR days_to_end >= {3 * horizon}
        )
        SELECT {FEATURE_COLUMNS}, target,
               CASE WHEN days_to_end = {horizon} THEN 2 WHEN days_to_end = {2 * horizon} THEN 1 ELSE 0 END AS fold
        FROM examples
        WHERE target_end = dt + {horizon} AND target_days = {horizon} AND stockout_hours = 0
        ORDER BY fold, store_id, product_id, dt
    """).fetchnumpy()
    return matrix(data), data["target"], data["fold"]


def holdout_series(db, horizon):
    return db.execute("SELECT count(*) FROM features WHERE dt = last_dt - ?::INTEGER", [horizon]).fetchone()[0]


def latest_rows(db):
    result = db.execute(f"""
        SELECT {FEATURE_COLUMNS}, store_id, product_id, dt::VARCHAR AS origin
        FROM features WHERE dt = last_dt ORDER BY store_id, product_id
    """).fetchnumpy()
    return matrix(result), result["store_id"], result["product_id"], result["origin"]


def matrix(data):
    columns = []
    for name in FEATURES:
        value = data[name].astype(np.float32)
        columns.append(np.ma.filled(value, np.nan))
    return np.column_stack(columns)
