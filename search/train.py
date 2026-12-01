"""Train a CPU LightGBM search ranker on the English ESCI judgments."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

import duckdb
import lightgbm as lgb
import numpy as np

from download import DATA, E5_REVISION, ESCI_REVISION, ROOT
from ranking import Encoder, FEATURES, Product, Query, features, keyword_scores


DEFAULT_MODEL = ROOT / "artifacts" / "ranker.json"
GAINS = np.array([0, 1, 3, 7])


def read_esci(args):
    with duckdb.connect(config={"threads": str(args.threads), "memory_limit": "4GB"}) as db:
        db.execute("""
            CREATE TEMP TABLE pairs AS
            WITH english AS (
                SELECT query_id, query, product_id, esci_label, split
                FROM read_parquet(?) WHERE product_locale = 'us' AND large_version = 1
            ), numbered AS (
                SELECT query_id, split, row_number() OVER (
                    PARTITION BY split ORDER BY md5(query_id::VARCHAR), query_id
                ) AS n
                FROM (SELECT DISTINCT query_id, split FROM english)
            )
            SELECT query_id, query, product_id,
                   CASE esci_label WHEN 'E' THEN 3 WHEN 'S' THEN 2 ELSE 0 END AS label,
                   CASE WHEN split = 'test' THEN 2 WHEN n <= ? THEN 1 ELSE 0 END AS fold
            FROM english JOIN numbered USING (query_id, split)
            WHERE (split = 'test' AND n <= ?)
               OR (split = 'train' AND (? = 0 OR n <= ? + ?))
        """, [str(DATA / "examples.parquet"), args.validation_queries, args.test_queries,
              args.train_queries, args.train_queries, args.validation_queries])
        queries = db.execute("SELECT DISTINCT query_id, query FROM pairs ORDER BY query_id").fetchall()
        products = db.execute("""
            SELECT product_id, coalesce(product_title, ''), coalesce(product_brand, ''),
                   concat_ws(' ', product_color, left(product_bullet_point, 800), left(product_description, 800))
            FROM read_parquet(?) JOIN (SELECT DISTINCT product_id FROM pairs) USING (product_id)
            WHERE product_locale = 'us' ORDER BY product_id
        """, [str(DATA / "products.parquet")]).fetchall()
        pairs = db.execute("""
            SELECT query_id, product_id, label, fold FROM pairs ORDER BY fold, query_id, product_id
        """).fetchnumpy()
    return queries, products, pairs


def group_sizes(keys):
    boundaries = np.flatnonzero(keys[1:] != keys[:-1]) + 1
    return np.diff(np.concatenate(([0], boundaries, [len(keys)])))


def ndcg(scores, labels, groups, k=10):
    discount = 1 / np.log2(np.arange(k) + 2)
    values = []
    offset = 0
    for size in groups:
        gains = GAINS[labels[offset:offset + size]]
        n = min(k, size)
        ideal = np.sort(gains)[::-1][:n] @ discount[:n]
        if ideal:
            order = np.argsort(-scores[offset:offset + size], kind="stable")[:n]
            values.append((gains[order] @ discount[:n]) / ideal)
        offset += size
    return float(np.mean(values)) if values else 0.0


def relevance_threshold(scores, labels):
    order = np.argsort(-scores, kind="stable")
    sorted_scores = scores[order]
    positive = labels[order] >= 2
    endpoints = np.r_[np.flatnonzero(sorted_scores[1:] != sorted_scores[:-1]), len(scores) - 1]
    f1 = 2 * np.cumsum(positive)[endpoints] / (endpoints + 1 + positive.sum())
    return float(sorted_scores[endpoints[np.argmax(f1)]])


def train(args):
    started = perf_counter()
    query_rows, product_rows, pairs = read_esci(args)
    products = {key: Product(name, brand, detail) for key, name, brand, detail in product_rows}
    queries = {key: Query(text) for key, text in query_rows}
    print(f"Selected {len(pairs['label']):,} judgments across {len(queries):,} queries and {len(products):,} products", flush=True)
    encoder = Encoder(args.threads)
    query_vectors = encoder.encode([query.text for query in queries.values()], prefix="query", report_every=2000)
    product_vectors = encoder.encode([product.text for product in products.values()], prefix="passage", report_every=2000)
    query_index = {key: i for i, key in enumerate(queries)}
    product_index = {key: i for i, key in enumerate(products)}
    matrix = np.empty((len(pairs["label"]), len(FEATURES)), dtype=np.float32)
    for i, (qid, pid) in enumerate(zip(pairs["query_id"], pairs["product_id"])):
        similarity = query_vectors[query_index[qid]] @ product_vectors[product_index[pid]]
        matrix[i] = features(queries[qid], products[pid], similarity)

    folds = []
    for number in range(3):
        mask = pairs["fold"] == number
        if not mask.any():
            raise ValueError("Train, validation and test each need query judgments")
        folds.append((matrix[mask], pairs["label"][mask], group_sizes(pairs["query_id"][mask])))
    train_x, train_labels, train_groups = folds[0]
    validation_x, validation_labels, validation_groups = folds[1]
    training = lgb.Dataset(train_x, train_labels, group=train_groups, feature_name=FEATURES)
    validation = lgb.Dataset(validation_x, validation_labels, group=validation_groups, reference=training)
    model = lgb.train(
        {"objective": "lambdarank", "metric": "ndcg", "eval_at": [10], "num_threads": args.threads,
         "verbosity": -1, "learning_rate": 0.06, "num_leaves": 23, "seed": 42,
         "deterministic": True, "force_col_wise": True},
        training, num_boost_round=240, valid_sets=[validation], callbacks=[lgb.early_stopping(20, verbose=False)],
    )
    threshold = relevance_threshold(model.predict(validation_x, num_threads=args.threads), validation_labels)
    test_x, test_labels, test_groups = folds[2]
    scores = model.predict(test_x, num_threads=args.threads)
    result = {
        "format": 1,
        "dataset_revision": ESCI_REVISION,
        "encoder_revision": E5_REVISION,
        "features": FEATURES,
        "threshold": threshold,
        "query_counts": dict(zip(("train", "validation", "test"), (len(group) for _, _, group in folds))),
        "judgment_counts": dict(zip(("train", "validation", "test"), (len(y) for _, y, _ in folds))),
        "test_ndcg_at_10": {
            "keyword": ndcg(keyword_scores(test_x), test_labels, test_groups),
            "semantic": ndcg(test_x[:, -1], test_labels, test_groups),
            "trained": ndcg(scores, test_labels, test_groups),
        },
        "seconds": round(perf_counter() - started, 1),
        "packages": {package: version(package) for package in ("duckdb", "lightgbm", "numpy", "onnxruntime", "tokenizers", "rapidfuzz")},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=args.output.parent, mode="w", encoding="utf-8", delete=False) as file:
        pending = Path(file.name)
        try:
            with file:
                json.dump({**result, "model": model.model_to_string()}, file)
            pending.replace(args.output)
        finally:
            pending.unlink(missing_ok=True)
    print(json.dumps(result, indent=2), flush=True)
    print(f"Saved {args.output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train-queries", type=int, default=5000, help="Use 0 for all eligible training queries")
    parser.add_argument("--validation-queries", type=int, default=800)
    parser.add_argument("--test-queries", type=int, default=1000)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--output", type=Path, default=DEFAULT_MODEL)
    options = parser.parse_args()
    if options.train_queries < 0 or min(options.validation_queries, options.test_queries, options.threads) < 1:
        parser.error("Query counts and thread count must be positive (0 is allowed for --train-queries)")
    train(options)
