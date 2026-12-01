"""Features shared by ESCI training and storefront inference."""

from dataclasses import dataclass
from functools import cached_property
import re

import numpy as np
import onnxruntime as ort
from rapidfuzz.fuzz import token_set_ratio
from tokenizers import Tokenizer

from download import DATA


FEATURES = ["exact_title", "title_phrase", "exact_brand", "title_coverage", "detail_coverage", "fuzzy_title", "semantic"]
STOP_WORDS = {"a", "an", "and", "for", "in", "my", "of", "on", "the", "to", "with"}
MAX_TOKENS = 96


def normalize(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


@dataclass(frozen=True)
class Query:
    text: str

    @cached_property
    def normalized(self):
        return normalize(self.text)

    @cached_property
    def terms(self):
        terms = set(self.normalized.split())
        return terms - STOP_WORDS or terms


@dataclass(frozen=True)
class Product:
    name: str
    brand: str
    details: str

    @cached_property
    def title(self):
        return normalize(self.name)

    @cached_property
    def normalized_brand(self):
        return normalize(self.brand)

    @cached_property
    def title_terms(self):
        return set(self.title.split())

    @cached_property
    def detail_terms(self):
        return set(normalize(f"{self.brand} {self.details}").split())

    @property
    def text(self):
        return f"{self.name} {self.brand} {self.details}"


def features(query, product, similarity):
    text = query.normalized
    terms = query.terms
    length = max(1, len(terms))
    return (
        bool(text) and text == product.title,
        bool(text) and f" {text} " in f" {product.title} ",
        bool(text) and text == product.normalized_brand,
        len(terms & product.title_terms) / length,
        len(terms & product.detail_terms) / length,
        token_set_ratio(text, product.title) / 100,
        similarity,
    )


def keyword_scores(matrix):
    return matrix[:, :-1] @ np.array([4, 2, 3, 1.5, 1.0, 0.35], dtype=np.float32)


class Encoder:
    def __init__(self, threads):
        self.tokenizer = Tokenizer.from_file(str(DATA / "tokenizer.json"))
        self.tokenizer.enable_padding()
        self.tokenizer.enable_truncation(max_length=MAX_TOKENS)
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(DATA / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self.inputs = [item.name for item in self.session.get_inputs()]

    def encode(self, texts, *, prefix, batch_size=64, report_every=0):
        vectors = np.empty((len(texts), 384), dtype=np.float32)
        for start in range(0, len(texts), batch_size):
            encodings = self.tokenizer.encode_batch([f"{prefix}: {text}" for text in texts[start:start + batch_size]])
            mask = np.asarray([item.attention_mask for item in encodings], dtype=np.int64)
            inputs = {
                "input_ids": np.asarray([item.ids for item in encodings], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.asarray([item.type_ids for item in encodings], dtype=np.int64),
            }
            hidden, = self.session.run(["last_hidden_state"], {name: inputs[name] for name in self.inputs})
            pooled = np.einsum("bsh,bs->bh", hidden, mask, dtype=np.float32, casting="unsafe")
            end = start + len(pooled)
            vectors[start:end] = pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            if report_every and end // report_every > start // report_every:
                print(f"Embedded {end:,}/{len(texts):,} {prefix} texts", flush=True)
        return vectors
