"""Compare both search engines through the running Bloom product API."""

import argparse
import json
import math
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import urlopen

from download import ROOT


def search(base_url, case, engine):
    params = {field: case[field] for field in ("q", "category", "type", "sort") if field in case}
    params["search"] = engine
    started = perf_counter()
    with urlopen(f"{base_url.rstrip('/')}/api/products?{urlencode(params)}", timeout=6) as response:
        actual = response.headers.get("X-Bloom-Search")
        items = json.load(response)
    if actual != engine:
        raise RuntimeError(f"Expected {engine} for {case['q']!r}, received {actual!r}. Check the API and ranker.")
    return items, (perf_counter() - started) * 1000


def measure(base_url, cases, engine):
    ndcgs, times = [], []
    hit_at_1 = empty = negative = price_violations = 0
    misses = []
    for case in cases:
        items, elapsed_ms = search(base_url, case, engine)
        times.append(elapsed_ms)
        relevant = set(case["relevant"])
        if "ceilingCents" in case:
            price_violations += sum(item["priceCents"] > case["ceilingCents"] for item in items)
        if not relevant:
            empty += not items
            negative += 1
            if items:
                misses.append({"q": case["q"], "top": items[0]["slug"], "relevant": []})
            continue
        top = [item["slug"] for item in items[:5]]
        if top and top[0] in relevant:
            hit_at_1 += 1
        else:
            misses.append({"q": case["q"], "top": top[0] if top else None, "relevant": case["relevant"]})
        dcg = sum(1 / math.log2(i + 2) for i, slug in enumerate(top) if slug in relevant)
        ideal = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), 5)))
        ndcgs.append(dcg / ideal)
    times.sort()
    return {
        "ndcg_at_5": round(sum(ndcgs) / len(ndcgs), 4),
        "hit_at_1": hit_at_1,
        "queries_with_matches": len(ndcgs),
        "correct_empty_results": empty,
        "queries_without_matches": negative,
        "price_violations": price_violations,
        "p95_ms": round(times[math.ceil(0.95 * len(times)) - 1], 1),
        "misses": misses,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:4102")
    parser.add_argument("--query", help="Show the top five results from both engines for one query")
    parser.add_argument("--output", help="Write the full report, including misses, to this file")
    args = parser.parse_args()
    engines = ("classic", "trained")
    if args.query:
        for engine in engines:
            items, ms = search(args.url, {"q": args.query}, engine)
            print(f"\n{engine} ({ms:.1f} ms)")
            for item in items[:5]:
                print(f"  {item['name']}  ${item['priceCents'] / 100:.2f}")
            if not items:
                print("  No results")
    else:
        cases = json.loads((ROOT / "bloom_queries.json").read_text(encoding="utf-8"))
        report = {engine: measure(args.url, cases, engine) for engine in engines}
        if args.output:
            with open(args.output, "w", encoding="utf-8") as file:
                json.dump(report, file, indent=2)
        print(json.dumps({engine: {key: value for key, value in result.items() if key != "misses"}
                          for engine, result in report.items()}, indent=2))
