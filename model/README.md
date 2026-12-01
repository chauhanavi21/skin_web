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

## Compare a larger training run

Train a candidate with 6,000 English queries using the same validation and test
query counts as the pilot. Save it as a separate artifact so both versions can
be evaluated against the same catalog.

```powershell
.\model\.venv\Scripts\python.exe model/train.py --train-queries 6000 --validation-queries 400 --test-queries 600 --output model/artifacts/ranker-expanded.json
```

Start the candidate in another terminal at the repository root.

```powershell
$env:BLOOM_SEARCH_MODEL = (Resolve-Path model/artifacts/ranker-expanded.json).Path
.\model\.venv\Scripts\python.exe -m uvicorn service:app --app-dir model --host 127.0.0.1 --port 8768
```

Run a second backend on port 4103 with `BLOOM_SEARCH_URL` set to
`http://127.0.0.1:8768`. The comparison checks that both endpoints serve the same
catalog fields and measures classic search, the pilot, and the candidate.

```powershell
python model/compare.py --candidate-url http://127.0.0.1:4103 --output model/artifacts/bloom-expanded-eval.json
```

Use `--cases path/to/labeled-shopper-queries.json` to evaluate queries collected
from the destination storefront. Each entry has a `q` string and a `relevant` list
of expected product slugs. Use an empty list for a query with no catalog match.
The existing fixture also shows optional category, product type, and price
expectations.

### Expanded run results

The expanded model trained on 111,226 judgments in 17 minutes 33 seconds on
the CPU. Both rankers used the same 600 ESCI holdout queries and the same
87 Bloom cases.

| Measure | Pilot | Expanded |
| --- | ---: | ---: |
| Held-out ESCI nDCG@10 | 0.90157 | 0.90182 |
| Relevant first result, Bloom | 77 / 79 | 78 / 79 |
| Bloom nDCG@5 on queries with a match | 0.9890 | 0.9938 |
| Correct empty results | 8 / 8 | 8 / 8 |
| Price violations | 0 | 0 |
| Warm API p95, median of three runs | 37.3 ms | 36.5 ms |

Use `BLOOM_SEARCH_MODEL` with the expanded artifact to serve this version in
the preview. The benchmark covers Bloom's seeded products. The next evaluation
requires labeled queries from actual shoppers.

## Sources

- Amazon publishes the Shopping Queries dataset under Apache-2.0. [Dataset](https://github.com/amazon-science/esci-data)
- The service uses the publisher's MIT-licensed quantized ONNX weights. [E5-small-v2](https://huggingface.co/intfloat/e5-small-v2)
