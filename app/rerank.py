"""Re-ranking with a small cross-encoder.

Vector search compares a question and a part as two separate vectors. A
cross-encoder reads the question and the part together, so it judges better
how well the part answers the question, but it is slower. So it only orders
the best candidates that hybrid search found, and that order is one more vote
in the fusion (README: Retrieval measurements).

This file is the only one that loads the model library (onnxruntime).
"""
from functools import cache
from pathlib import Path

from fastembed.rerank.cross_encoder import TextCrossEncoder

RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"  # 80 MB, Apache-2.0
RERANK_CANDIDATES = 20
# Parts the cross-encoder scores below this are dropped (the best part always stays).
# None: no floor yet; it is set from the QASPER measurement.
MIN_RERANK_SCORE: float | None = None
# The Docker build downloads the model here, so the server never downloads it.
MODEL_DIR = Path(__file__).resolve().parent.parent / "models"


@cache
def cross_encoder() -> TextCrossEncoder:
    return TextCrossEncoder(RERANK_MODEL, cache_dir=str(MODEL_DIR))


def rerank_scores(query: str, texts: list[str]) -> list[float]:
    """One score per text; higher means a better answer to the query."""
    # One pair at a time: the lowest memory peak (measured about +200 MB in all), for a 1 GB server.
    return list(cross_encoder().rerank(query, texts, batch_size=1))
