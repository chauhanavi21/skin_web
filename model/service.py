"""Serve the trained ranker with uvicorn on the local machine."""

from contextlib import asynccontextmanager
from functools import lru_cache
import json
import os
from pathlib import Path

from fastapi import FastAPI, Request
import lightgbm as lgb
import numpy as np
from pydantic import BaseModel, Field
from rapidfuzz.distance import DamerauLevenshtein

from download import E5_REVISION, ROOT
from ranking import Encoder, FEATURES, Product, Query, features, normalize


MIN_SEMANTIC_SIMILARITY = 0.83


def correct_title_terms(terms, vocabulary):
    corrected = terms & vocabulary
    for term in terms - vocabulary:
        limit = 2 if len(term) >= 6 else 1
        distances = [
            (DamerauLevenshtein.distance(term, word, score_cutoff=limit), word)
            for word in vocabulary if len(term) >= 4 and word.startswith(term[0])
        ]
        distances.sort()
        if not distances or distances[0][0] > limit or (len(distances) > 1 and distances[0][0] == distances[1][0]):
            return set()
        corrected.add(distances[0][1])
    return corrected if corrected != terms else set()


class CatalogProduct(BaseModel):
    id: int
    name: str
    brand: str = ""
    type: str = ""
    description: str = ""
    ingredients: str = ""


class RankRequest(BaseModel):
    query: str = Field(min_length=1, max_length=512)
    products: list[CatalogProduct]


class Ranker:
    def __init__(self, model_path):
        artifact = json.loads(model_path.read_text(encoding="utf-8"))
        if artifact["format"] != 1 or artifact["encoder_revision"] != E5_REVISION or artifact["features"] != FEATURES:
            raise ValueError("Incompatible search model. Re-run train.py with the current search code.")
        self.model = lgb.Booster(model_str=artifact["model"])
        self.threshold = artifact["threshold"]
        self.encoder = Encoder(4)

    @lru_cache(maxsize=16)
    def catalog_vectors(self, texts):
        # The full product text is the cache key so catalog edits refresh embeddings.
        return self.encoder.encode(texts, prefix="passage")

    def rank(self, request):
        query = Query(request.query)
        if not request.products or not query.terms:
            return []
        documents = [Product(p.name, p.brand, f"{p.type} {p.description} {p.ingredients}") for p in request.products]
        query_vector = self.encoder.encode([query.text], prefix="query")[0]
        similarities = self.catalog_vectors(tuple(p.text for p in documents)) @ query_vector
        matrix = np.asarray([features(query, p, sim) for p, sim in zip(documents, similarities)], dtype=np.float32)
        scores = self.model.predict(matrix, num_threads=1)
        exact_title = matrix[:, 0]
        exact_brand = matrix[:, 2]
        matches_title_terms = matrix[:, 3] == 1
        matches_detail_terms = matrix[:, 4] == 1
        semantic_match = (similarities >= MIN_SEMANTIC_SIMILARITY) & (scores >= self.threshold)
        match = matches_title_terms | matches_detail_terms | (exact_brand == 1) | semantic_match

        # When the query names a catalog type, retain matches for that type and literal product names.
        types = [normalize(product.type) for product in request.products]
        query_phrase = f" {query.normalized} "
        requested_types = {kind for kind in types if kind and f" {kind} " in query_phrase}
        if requested_types:
            match &= matches_title_terms | np.array([kind in requested_types for kind in types])
        order = np.lexsort((-scores, -exact_brand, -exact_title))
        if not match.any() and not requested_types:
            vocabulary = set.union(*(doc.title_terms for doc in documents))
            corrected = correct_title_terms(query.terms, vocabulary)
            if corrected:
                match = [corrected <= doc.title_terms for doc in documents]
        return [request.products[i].id for i in order if match[i]]


@asynccontextmanager
async def lifespan(app):
    model_path = Path(os.environ.get("BLOOM_SEARCH_MODEL", ROOT / "artifacts" / "ranker.json"))
    app.state.ranker = Ranker(model_path)
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/rank")
def rank(body: RankRequest, request: Request):
    return {"ids": request.app.state.ranker.rank(body)}
