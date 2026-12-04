import argparse
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from qdrant_client import QdrantClient, models

from app.documents import DEFAULT_CHUNK_SIZE
from app.embeddings import EMBEDDING_MODEL, create_embeddings
from app.hybrid import document_vector, fuse_with_rerank, query_vector, reciprocal_rank_fusion
from app.rerank import RERANK_CANDIDATES, RERANK_MODEL, rerank_scores
from app.vector_store import (
    COLLECTION_NAME,
    KEYWORD_COLLECTION,
    ensure_collection,
)
from benchmarks.hotpotqa_chunks import prepare_case_documents
from benchmarks.hotpotqa_dataset import (
    BASELINE_CASE_COUNT,
    DATASET_FILE_PATH,
    DATASET_REPOSITORY,
    DATASET_REVISION,
    DEFAULT_SELECTION_SEED,
    HotpotQACase,
    load_hotpotqa_cases,
)
from benchmarks.hotpotqa_metrics import (
    RetrievalMetrics,
    aggregate_retrieval_metrics,
    calculate_retrieval_metrics,
)

EmbeddingFunction = Callable[[list[str]], list[list[float]]]
RerankFunction = Callable[[str, list[str]], list[float]]


@dataclass(frozen=True)
class RetrievedChunk:
    rank: int
    document_title: str
    chunk_index: int
    score: float
    text: str


@dataclass(frozen=True)
class RetrievalCaseResult:
    dataset_id: str
    question: str
    expected_answer: str
    supporting_document_titles: tuple[str, ...]
    metrics: RetrievalMetrics
    retrieved_chunks: tuple[RetrievedChunk, ...]


def evaluate_retrieval_case(
    case: HotpotQACase,
    limit: int = 5,
    embedding_function: EmbeddingFunction = create_embeddings,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = 0,
    hybrid: bool = False,
    rerank_function: RerankFunction | None = None,
) -> RetrievalCaseResult:
    if limit <= 0:
        raise ValueError("limit must be greater than zero")

    documents = prepare_case_documents(case, chunk_size=chunk_size, overlap=overlap)
    chunks = [
        (document.title, chunk)
        for document in documents
        for chunk in document.chunks
    ]
    embedding_inputs = [chunk.text for _, chunk in chunks] + [case.question]
    embeddings = embedding_function(embedding_inputs)
    if len(embeddings) != len(embedding_inputs):
        raise ValueError("embedding count does not match input count")

    ranked = search_texts(
        case.question, embeddings[-1], [chunk.text for _, chunk in chunks], embeddings[:-1],
        limit, hybrid, rerank_function,
    )
    retrieved_chunks = tuple(
        RetrievedChunk(
            rank=rank,
            document_title=chunks[index][0],
            chunk_index=chunks[index][1].chunk_index,
            score=score,
            text=chunks[index][1].text,
        )
        for rank, (index, score) in enumerate(ranked, start=1)
    )
    metrics = calculate_retrieval_metrics(
        case.supporting_document_titles,
        [chunk.document_title for chunk in retrieved_chunks],
        limit=limit,
    )
    return RetrievalCaseResult(
        dataset_id=case.dataset_id,
        question=case.question,
        expected_answer=case.answer,
        supporting_document_titles=case.supporting_document_titles,
        metrics=metrics,
        retrieved_chunks=retrieved_chunks,
    )


def search_texts(
    question: str,
    question_embedding: list[float],
    texts: list[str],
    embeddings: list[list[float]],
    limit: int,
    hybrid: bool = False,
    rerank_function: RerankFunction | None = None,
    min_rerank_score: float | None = None,
) -> list[tuple[int, float]]:
    """(index into texts, score) of the best `limit` texts, best first.

    Hybrid uses the same candidate counts and fusion as the app (SPEC 22.1).
    With a rerank function, the cross-encoder orders the best fused candidates,
    and that order is a third vote in the fusion. With min_rerank_score, parts it scores
    lower are dropped, except the best one (QASPER: this lost evidence, so the app has no floor).
    """
    client = QdrantClient(":memory:")
    try:
        ensure_collection(client)
        client.upsert(
            collection_name=COLLECTION_NAME,
            points=[models.PointStruct(id=index, vector=vector) for index, vector in enumerate(embeddings)],
            wait=True,
        )
        candidates = limit * 4 if hybrid else limit
        dense = client.query_points(
            collection_name=COLLECTION_NAME, query=question_embedding, limit=candidates,
        ).points
        if not hybrid:
            return [(point.id, point.score) for point in dense]
        rankings = [[point.id for point in dense], keyword_ranking(client, texts, question, candidates)]
    finally:
        client.close()
    fused = reciprocal_rank_fusion(rankings)
    if not rerank_function:
        return list(fused.items())[:limit]
    top = list(fused)[:max(limit, RERANK_CANDIDATES)]
    scores = dict(zip(top, rerank_function(question, [texts[index] for index in top])))
    best = fuse_with_rerank(rankings, scores, limit)
    if min_rerank_score is None:
        return best
    return best[:1] + [(index, score) for index, score in best[1:] if scores[index] >= min_rerank_score]


def keyword_ranking(client: QdrantClient, texts: list[str], question: str, limit: int) -> list[int]:
    points = [
        models.PointStruct(id=index, vector={"bm25": vector})
        for index, text in enumerate(texts)
        if (vector := document_vector(text)).indices
    ]
    query = query_vector(question)
    if not points or not query.indices:
        return []
    client.upsert(collection_name=KEYWORD_COLLECTION, points=points, wait=True)
    hits = client.query_points(
        collection_name=KEYWORD_COLLECTION, query=query, using="bm25", limit=limit,
    ).points
    return [hit.id for hit in hits]


def create_report(
    results: list[RetrievalCaseResult],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = 0,
    hybrid: bool = False,
    rerank: bool = False,
) -> dict[str, object]:
    aggregate = aggregate_retrieval_metrics(
        [result.metrics for result in results]
    )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "dataset_repository": DATASET_REPOSITORY,
            "dataset_revision": DATASET_REVISION,
            "dataset_file_path": DATASET_FILE_PATH,
            "selection_seed": DEFAULT_SELECTION_SEED,
            "case_count": len(results),
            "retrieval_limit": aggregate.limit,
            "embedding_model": EMBEDDING_MODEL,
            "chunking_strategy": "sentence_aware",
            "chunk_size": chunk_size,
            "chunk_overlap": overlap,
            "retrieval": (
                f"hybrid (dense + BM25 + cross-encoder order of top {RERANK_CANDIDATES} ({RERANK_MODEL}), RRF k=60)"
                if rerank else "hybrid (dense + BM25, RRF k=60)" if hybrid else "dense"
            ),
        },
        "aggregate": asdict(aggregate),
        "cases": [asdict(result) for result in results],
    }


def write_report(report: dict[str, object], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run live semantic retrieval against pinned HotpotQA cases."
    )
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help=(
            "Number of cases to run; defaults to 1 to limit API usage. "
            f"Use {BASELINE_CASE_COUNT} for the comparison baseline."
        ),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Number of chunks retrieved per question.",
    )
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    parser.add_argument("--overlap", type=int, default=0, help="Characters repeated between chunks.")
    parser.add_argument("--hybrid", action="store_true", help="Dense + keyword search with RRF.")
    parser.add_argument("--rerank", action="store_true", help="Add the cross-encoder order of the top candidates as a third vote (with --hybrid).")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("benchmark_results/hotpotqa_retrieval.json"),
        help="JSON output path.",
    )
    args = parser.parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit(
            "OPENAI_API_KEY is required. Run with '--env-file .env'."
        )

    cases = load_hotpotqa_cases(count=args.count)
    results = [
        evaluate_retrieval_case(
            case, limit=args.limit, chunk_size=args.chunk_size,
            overlap=args.overlap, hybrid=args.hybrid,
            rerank_function=rerank_scores if args.rerank else None,
        )
        for case in cases
    ]
    for index, result in enumerate(results, start=1):
        metrics = result.metrics
        print(
            f"[{index}/{len(results)}] {result.dataset_id}: "
            f"document recall@{args.limit}="
            f"{metrics.supporting_document_recall:.1%}, "
            f"complete={metrics.complete_support}, "
            f"mrr@{args.limit}={metrics.reciprocal_rank:.3f}"
        )

    report = create_report(results, args.chunk_size, args.overlap, args.hybrid, args.rerank)
    aggregate = report["aggregate"]
    print(
        f"Aggregate over {aggregate['case_count']} case(s): "
        f"document recall@{aggregate['limit']}="
        f"{aggregate['mean_supporting_document_recall']:.1%}, "
        f"complete@{aggregate['limit']}="
        f"{aggregate['complete_support_rate']:.1%}, "
        f"mrr@{aggregate['limit']}="
        f"{aggregate['mean_reciprocal_rank']:.3f}"
    )
    write_report(report, args.output)
    print(f"Saved detailed results to {args.output}")


if __name__ == "__main__":
    main()
