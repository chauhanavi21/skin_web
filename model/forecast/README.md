# Inventory forecasting

The model estimates total demand over 7 and 14 days for each store–product
pair. It reports the median and an upper quantile. The public demo uses
FreshRetailNet's normalized sales units. Train and evaluate on your own sales
history to get forecasts in your store's units.

## Train and run locally

Run these commands from the repository root with Python 3.11 or newer and
the shared `model/.venv` environment. If you already set up Bloom search,
use that environment for forecasting as well.

```powershell
python -m venv model/.venv
.\model\.venv\Scripts\python.exe -m pip install -r model/requirements.txt
.\model\.venv\Scripts\python.exe -m model.forecast.dataset
.\model\.venv\Scripts\python.exe -m model.forecast.train
.\model\.venv\Scripts\python.exe -m model.forecast.predict
```

Open `model/artifacts/forecast/inventory-dashboard.html` in a browser. The
dashboard works offline and lets you switch horizons and filter by store and
product. The same folder contains `inventory-forecast.csv`, `inventory-model.json`,
and `inventory-metrics.json`. The download is about 115 MB and is stored in
`model/data/forecast/`. The training run and prediction export use the CPU.

## Run on your own daily history

Both commands accept a CSV or Parquet file with `store_id`, `product_id`,
`dt` (YYYY-MM-DD), `sale_amount` (nonnegative units sold), and
`stock_hour6_22_cnt` (hours out of stock during the sales day). Include one
row per store–product and date, including zero-sale days, and supply stock
availability from the source system. A series needs 28 consecutive observations
and at least seven fully in-stock days in that period to receive a forecast.
Training also needs multiple time windows with uncensored sales.

```powershell
.\model\.venv\Scripts\python.exe -m model.forecast.train --history 'daily-sales.csv' --output-dir model/artifacts/forecast/store
.\model\.venv\Scripts\python.exe -m model.forecast.predict --history 'daily-sales.csv' --model model/artifacts/forecast/store/inventory-model.json --output-dir model/artifacts/forecast/store
```

Rerun prediction on a new history snapshot to refresh the dashboard. Use
`--as-of YYYY-MM-DD` to generate forecasts with history ending no later than
that date.

## Backtest

The input has 4.85 million daily observations across 50,000 store–product
series. Features use only observations available through the forecast date.
Validation precedes the held-out window for each horizon. Labels and test scores
use complete windows with no reported stockouts because recorded sales during
stockouts can understate demand.

Each horizon uses two LightGBM quantile models trained on past sales and
availability. The validation window sets the blend between the learned median
and a last-week baseline and calibrates the upper prediction. The holdout
measures error and coverage on later dates.

| Held-out measure | 7 days | 14 days |
| --- | ---: | ---: |
| Model median WAPE | 19.5% | 23.5% |
| Repeat last week WAPE | 20.3% | 27.0% |
| In-stock 28-day average WAPE | 25.1% | 25.0% |
| Actual demand at or below the nominal 90th percentile | 89.9% | 83.8% |
| Scored series with complete, in-stock targets | 5,828 | 2,208 |

WAPE is total absolute forecast error divided by total actual sales. These
results cover the eligible held-out series. The 14-day upper estimate
undercovers on that holdout. The public run generated forecasts for 47,932 series
with enough recent history.

FreshRetailNet-50K was published by Dingdong under CC BY 4.0. [Dataset and license](https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K)
