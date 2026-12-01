# Bloom search

Bloom can send a search query and the eligible products to a local model service. The
trained LightGBM ranker combines title, brand, and description matches with E5-small
embeddings. SQLite applies category, product type, featured, and price constraints to
the live catalog. Explicit storefront sorting applies to the matching products.

Training code and benchmark queries live in `model/`. Downloads go into `model/data/`,
and trained weights and benchmark reports go into `model/artifacts/`.

## Download and train on Windows

Create the environment and train the pilot from the repository root with Python 3.11 or newer.

```powershell
python -m venv model/.venv
.\model\.venv\Scripts\python.exe -m pip install -r model/requirements.txt
.\model\.venv\Scripts\python.exe model/download.py
.\model\.venv\Scripts\python.exe model/train.py --train-queries 1500 --validation-queries 400 --test-queries 600
```

The download is about 1.2 GB. The trainer samples English queries reproducibly, keeps
Amazon's official test queries held out, and uses a validation set drawn from the
official training split. Exact and substitute judgments receive relevance credit.
Complementary and irrelevant products receive zero gain. The training output compares
the learned ranker with keyword-only and embedding-only ranking on ESCI's candidate
lists. The artifact at `model/artifacts/ranker.json` includes the model, metrics,
threshold, source revisions, and training package versions.

Use `--train-queries 0` to use all eligible English training queries outside the
validation split. Use `--output path/to/ranker.json` to keep separate runs. Most run
time goes into encoding unique product descriptions on the CPU.

## Run the model and compare results

Run the model service and backend in separate terminals.

### Model service

```powershell
.\model\.venv\Scripts\python.exe -m uvicorn service:app --app-dir model --host 127.0.0.1 --port 8766
```

### Bloom backend

```powershell
cd backend
npm.cmd ci
$env:BLOOM_SEARCH_URL = "http://127.0.0.1:8766"
$env:PORT = "4102"
npm.cmd start
```

### Search comparison

Run the comparison for one query or the labeled catalog benchmark from the repository root.

```powershell
python model/compare.py --query "conditioner for dry hair"
python model/compare.py --query 'sunscreen under $20'
python model/compare.py --output model/artifacts/bloom-eval.json
```

To try the shop UI, enter `frontend`, run `npm.cmd ci`, set `$env:API_URL = "http://localhost:4102"`,
and run `npm.cmd run dev`. The same search endpoint is used by the storefront.

The backend uses classic search when `BLOOM_SEARCH_URL` is unset or the service fails.
Use `search=classic` to request the original behavior for comparison. The
`X-Bloom-Search` response header reports the engine that handled the request.
Price phrases include `under $20` (exclusive) and `up to $20` (inclusive).

The service accepts `POST /rank` with a `query` string and `products` array. Supply
an integer `id` and a `name` per product, plus any available `brand`, `type`,
`description`, and `ingredients`. It returns matching product IDs in order. To
serve an existing artifact on another machine, copy the artifact and run
`python model/download.py --encoder-only` before starting the service.

## Pilot results

The CPU run took 4 minutes 13 seconds and trained on 27,839 judgments across 1,500
queries. On 600 held-out ESCI queries, nDCG@10 was 0.890 for keyword matching,
0.901 for E5 similarity, and 0.902 for the learned ranker.

The storefront benchmark uses 87 hand-labeled queries against Bloom's 26 seeded
products. It includes exact titles, descriptions of what a shopper needs,
ingredients, spelling errors, price limits, and queries without a catalog match.
The service applies a minimum cosine similarity of 0.83 to semantic-only results
and tries a title spelling correction when the first pass yields no candidates.

| Measure | Classic search | Trained search |
| --- | ---: | ---: |
| Relevant first result | 35 / 79 | 77 / 79 |
| nDCG@5 on queries with a match | 0.433 | 0.989 |
| Correct empty results | 8 / 8 | 8 / 8 |
| Local API latency, p95 | 18 ms | 40 ms |

The query set represents the seed catalog. Use judgments from the target catalog
when evaluating on new products or storefronts.

## Sources

- Amazon publishes the Shopping Queries dataset under Apache-2.0. [Dataset](https://github.com/amazon-science/esci-data)
- The service uses the publisher's MIT-licensed quantized ONNX weights. [E5-small-v2](https://huggingface.co/intfloat/e5-small-v2)
