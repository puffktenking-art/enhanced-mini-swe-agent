"""Optional embedding ranking; the caller supplies its own embedding provider."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Sequence
from pathlib import Path

Embedder = Callable[[list[str]], Sequence[Sequence[float]]]


def cached_embedder(provider: Embedder, model: str, cache_dir: Path) -> Embedder:
    """Cache document vectors by model and content, including after a retry."""
    cache_dir.mkdir(parents=True, exist_ok=True)

    def embed(texts: list[str]) -> list[list[float]]:
        keys = [hashlib.sha256(f"{model}\0{text}".encode()).hexdigest() for text in texts]
        vectors: dict[str, list[float]] = {}
        missing: dict[str, str] = {}
        for key, value in zip(keys, texts):
            path = cache_dir / f"{key}.json"
            if path.exists():
                vectors[key] = json.loads(path.read_text(encoding="utf-8"))
            else:
                missing[key] = value
        if missing:
            received = provider(list(missing.values()))
            if len(received) != len(missing):
                raise ValueError("embedding provider returned an unexpected number of vectors")
            for key, vector in zip(missing, received):
                vectors[key] = list(vector)
                (cache_dir / f"{key}.json").write_text(json.dumps(vectors[key]), encoding="utf-8")
        return [vectors[key] for key in keys]

    return embed


def openai_embedder(model: str) -> Embedder:
    """Use OPENAI_API_KEY; caller supplies budget accounting and an optional cache."""
    from openai import OpenAI

    client = OpenAI()

    def embed(texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        response = client.embeddings.create(model=model, input=texts)
        return [item.embedding for item in sorted(response.data, key=lambda item: item.index)]

    return embed


def cosine_scores(query: str, documents: list[str], embed: Embedder) -> list[float]:
    vectors = embed([query, *documents])
    if len(vectors) != len(documents) + 1:
        raise ValueError("embedding provider returned an unexpected number of vectors")
    reference = vectors[0]
    scores: list[float] = []
    for vector in vectors[1:]:
        if len(vector) != len(reference):
            raise ValueError("embedding dimensions differ")
        denominator = math.sqrt(sum(x * x for x in reference) * sum(x * x for x in vector))
        scores.append(sum(x * y for x, y in zip(reference, vector)) / denominator if denominator else 0.0)
    return scores


def reciprocal_rank_fusion(rankings: list[list[int]], k: int = 60) -> dict[int, float]:
    if k < 1:
        raise ValueError("k must be positive")
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + position)
    return scores
