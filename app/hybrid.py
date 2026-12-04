"""Keyword (BM25) vectors and reciprocal rank fusion for hybrid search.

Dense vectors find chunks with the same meaning; keyword vectors find chunks
with the same rare words (names, terms, numbers). Each search returns a
ranked list, and reciprocal rank fusion merges the two lists by rank only,
because their scores are on different scales.
"""
import re
import zlib
from collections import Counter, defaultdict
from collections.abc import Hashable

from qdrant_client import models

# Standard BM25 settings: K1 limits how much repeating a word helps, B how much
# a long chunk is penalised. A 1000-character chunk has about 170 words.
K1 = 1.2
B = 0.75
AVERAGE_WORDS = 170
# The usual RRF constant: a lower rank adds 1 / (60 + rank).
RRF_K = 60


def tokenize(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def term_id(token: str) -> int:
    # CRC32 is stable across restarts (Python's hash() is not).
    return zlib.crc32(token.encode())


def document_vector(text: str) -> models.SparseVector:
    """BM25 term weights. Qdrant multiplies them by IDF (rarer words count more)."""
    counts = Counter(term_id(token) for token in tokenize(text))
    length_factor = K1 * (1 - B + B * sum(counts.values()) / AVERAGE_WORDS)
    return models.SparseVector(
        indices=list(counts),
        values=[count * (K1 + 1) / (count + length_factor) for count in counts.values()],
    )


def query_vector(text: str) -> models.SparseVector:
    indices = sorted({term_id(token) for token in tokenize(text)})
    return models.SparseVector(indices=indices, values=[1.0] * len(indices))


def reciprocal_rank_fusion(rankings: list[list[str]]) -> dict[str, float]:
    """Fused score per key; a key ranked high in either list ranks high overall."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, key in enumerate(ranking, start=1):
            scores[key] += 1 / (RRF_K + rank)
    return dict(sorted(scores.items(), key=lambda item: item[1], reverse=True))


def fuse_with_rerank(
    rankings: list[list[Hashable]],
    rerank_scores: dict[Hashable, float],
    limit: int,
    min_rerank_score: float | None = None,
) -> list[tuple[Hashable, float]]:
    """The best `limit` keys by RRF, with the re-ranker's order as one more vote.

    `rerank_scores` holds the cross-encoder score of each candidate it read. With
    min_rerank_score, a part it scores lower is dropped, except the best part, so
    the answer model never gets parts the cross-encoder finds off-topic.
    """
    order = sorted(rerank_scores, key=rerank_scores.__getitem__, reverse=True)
    fused = reciprocal_rank_fusion(rankings + [order]).items()
    # Only parts the re-ranker read: a keyword hit whose main record is gone has no text or score.
    best = [(key, score) for key, score in fused if key in rerank_scores][:limit]
    if min_rerank_score is None:
        return best
    return best[:1] + [(key, score) for key, score in best[1:] if rerank_scores[key] >= min_rerank_score]
