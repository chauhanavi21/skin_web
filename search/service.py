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

from download import E5_REVISION, ROOT
from ranking import Encoder, FEATURES, Product, Query, features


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
        match = (scores >= self.threshold) | (matrix[:, 3] == 1) | (matrix[:, 4] == 1) | (exact_brand == 1)
        order = np.lexsort((-scores, -exact_brand, -exact_title))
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
