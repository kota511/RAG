"""Compare two ways to cut a PDF into parts: page by page, and across short page ends.

Free to run: no OpenAI calls. It reports the part sizes and a keyword-search check:
a sentence from the book is the query, and the part that holds it should rank first.
Run: uv run python -m benchmarks.pdf_chunks book.pdf
"""
import argparse
import json
import random
import re
import statistics
from pathlib import Path

from qdrant_client import QdrantClient, models

from app.documents import CHUNK_OVERLAP, chunk_pages, chunk_text, extract_pdf_pages
from app.hybrid import document_vector, query_vector
from app.vector_store import KEYWORD_COLLECTION, ensure_collection

MIN_QUERY_LENGTH = 30


def size_summary(chunks: list[str]) -> dict[str, float]:
    sizes = sorted(len(chunk) for chunk in chunks)
    deciles = statistics.quantiles(sizes, n=10)
    return {
        "parts": len(sizes),
        "median": statistics.median(sizes),
        "shortest": sizes[0],
        "p10": round(deciles[0]),
        "p90": round(deciles[-1]),
        "longest": sizes[-1],
        "under_300": sum(size < 300 for size in sizes),
    }


def pick_sentences(pages: list[str], count: int, seed: int) -> list[str]:
    sentences = [
        " ".join(sentence.split())
        for page in pages
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", page)
        if len(sentence.strip()) >= MIN_QUERY_LENGTH
    ]
    return random.Random(seed).sample(sentences, min(count, len(sentences)))


def keyword_mrr(chunks: list[str], queries: list[str], limit: int = 5) -> float:
    """Mean reciprocal rank of the first part that holds the query sentence (BM25, as the app)."""
    client = QdrantClient(":memory:")
    try:
        ensure_collection(client)
        client.upsert(
            collection_name=KEYWORD_COLLECTION,
            points=[
                models.PointStruct(id=index, vector={"bm25": document_vector(chunk)})
                for index, chunk in enumerate(chunks)
            ],
        )
        total = 0.0
        for query in queries:
            hits = client.query_points(
                collection_name=KEYWORD_COLLECTION, query=query_vector(query), using="bm25", limit=limit,
            ).points
            ranks = [rank for rank, hit in enumerate(hits, start=1) if query in " ".join(chunks[hit.id].split())]
            total += 1 / ranks[0] if ranks else 0.0
        return total / len(queries)
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--queries", type=int, default=300)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output", type=Path, default=Path("benchmark_results/pdf_chunks.json"))
    args = parser.parse_args()

    pages = extract_pdf_pages(args.pdf.read_bytes())
    queries = pick_sentences(pages, args.queries, args.seed)
    methods = {
        "page_by_page": [chunk for page in pages for chunk in chunk_text(page, overlap=CHUNK_OVERLAP)],
        "across_short_page_ends": [chunk for chunk, _ in chunk_pages(pages, overlap=CHUNK_OVERLAP)],
    }
    report = {
        "pages": len(pages),
        "queries": len(queries),
        "seed": args.seed,
        "methods": {
            name: {**size_summary(chunks), "keyword_mrr@5": round(keyword_mrr(chunks, queries), 3)}
            for name, chunks in methods.items()
        },
    }
    print(json.dumps(report, indent=2))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
