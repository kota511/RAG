import json
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from app.vector_store import EMBEDDING_SIZE
from benchmarks.hotpotqa_dataset import BenchmarkDocument, HotpotQACase
from benchmarks.hotpotqa_metrics import RetrievalMetrics
from benchmarks.hotpotqa_retrieval import (
    RetrievalCaseResult,
    RetrievedChunk,
    create_report,
    evaluate_retrieval_case,
    search_texts,
    write_report,
)


def vector(first: float, second: float) -> list[float]:
    return [first, second] + [0.0] * (EMBEDDING_SIZE - 2)


def benchmark_case() -> HotpotQACase:
    return HotpotQACase(
        dataset_id="case-1",
        question="Where is the evidence?",
        answer="Relevant",
        documents=(
            BenchmarkDocument(
                title="Relevant",
                sentences=("The evidence is here.",),
            ),
            BenchmarkDocument(
                title="Missing",
                sentences=("The second fact is here.",),
            ),
        ),
        supporting_document_titles=("Relevant", "Missing"),
    )


def test_evaluates_retrieval_with_batched_embeddings() -> None:
    embeddings_by_text = {
        "Relevant The evidence is here.": vector(1.0, 0.0),
        "Missing The second fact is here.": vector(0.0, 1.0),
        "Where is the evidence?": vector(1.0, 0.0),
    }
    create_embeddings = Mock(
        side_effect=lambda texts: [
            embeddings_by_text[text]
            for text in texts
        ]
    )

    result = evaluate_retrieval_case(
        benchmark_case(),
        limit=1,
        embedding_function=create_embeddings,
    )

    assert result.metrics == RetrievalMetrics(
        limit=1,
        supporting_document_count=2,
        matched_supporting_document_count=1,
        supporting_document_recall=0.5,
        complete_support=False,
        reciprocal_rank=1.0,
    )
    assert result.retrieved_chunks == (
        RetrievedChunk(
            rank=1,
            document_title="Relevant",
            chunk_index=0,
            score=pytest.approx(1.0),
            text="Relevant The evidence is here.",
        ),
    )
    assert create_embeddings.call_args_list == [
        call(
            [
                "Relevant The evidence is here.",
                "Missing The second fact is here.",
                "Where is the evidence?",
            ]
        )
    ]


def test_rejects_missing_chunk_embeddings() -> None:
    with pytest.raises(
        ValueError,
        match="embedding count does not match input count",
    ):
        evaluate_retrieval_case(
            benchmark_case(),
            embedding_function=lambda _texts: [],
        )


def test_writes_json_report(tmp_path: Path) -> None:
    case_result = RetrievalCaseResult(
        dataset_id="case-1",
        question="Question?",
        expected_answer="Answer",
        supporting_document_titles=("Document",),
        metrics=RetrievalMetrics(5, 1, 1, 1.0, True, 1.0),
        retrieved_chunks=(),
    )
    report = create_report([case_result])
    output_path = tmp_path / "report.json"

    write_report(report, output_path)

    saved = json.loads(output_path.read_text(encoding="utf-8"))
    assert saved["config"]["retrieval_limit"] == 5
    assert saved["config"]["chunking_strategy"] == "sentence_aware"
    assert saved["config"]["chunk_size"] == 1000
    assert saved["config"]["chunk_overlap"] == 0
    assert saved["aggregate"] == {
        "limit": 5,
        "case_count": 1,
        "mean_supporting_document_recall": 1.0,
        "complete_support_rate": 1.0,
        "mean_reciprocal_rank": 1.0,
    }
    assert saved["cases"][0]["dataset_id"] == "case-1"


def test_rerank_order_is_a_third_vote_in_the_fusion() -> None:
    # Meaning and keyword search both rank "Relevant" first; the re-ranker prefers
    # the second fact. As one vote of three, it cannot overturn the other two.
    embeddings = {"Relevant The evidence is here.": vector(1.0, 0.0),
                  "Missing The second fact is here.": vector(0.0, 1.0),
                  "Where is the evidence?": vector(1.0, 0.0)}
    reranked: list[list[str]] = []

    def rerank(query: str, texts: list[str]) -> list[float]:
        reranked.append(texts)
        return [5.0 if "second fact" in text else 0.0 for text in texts]

    result = evaluate_retrieval_case(
        benchmark_case(), limit=1, hybrid=True, rerank_function=rerank,
        embedding_function=lambda texts: [embeddings[text] for text in texts],
    )

    assert len(reranked[0]) == 2  # every fused candidate is scored, not only the top `limit`
    assert [chunk.document_title for chunk in result.retrieved_chunks] == ["Relevant"]
    assert result.retrieved_chunks[0].score == pytest.approx(2 / 61 + 1 / 62)


def test_rerank_floor_drops_low_scores_but_keeps_the_best_part() -> None:
    # Part 0 is first in meaning and keyword search, so it is the best fused part,
    # although the re-ranker scores it (and part 2) below the floor.
    texts = ["alpha alpha", "beta", "gamma"]
    embeddings = [vector(1.0, 0.0), vector(0.8, 0.6), vector(0.0, 1.0)]

    def search(floor: float) -> list[int]:
        result = search_texts(
            "alpha", vector(1.0, 0.0), texts, embeddings, limit=3, hybrid=True,
            rerank_function=lambda query, parts: [-5.0, 5.0, -5.0], min_rerank_score=floor,
        )
        return [index for index, _ in result]

    assert search(0.0) == [0, 1]  # part 2 is dropped; part 0 stays below the floor
    assert search(10.0) == [0]  # every score is below the floor; only the best stays


def test_report_names_the_reranker() -> None:
    case_result = RetrievalCaseResult("case-1", "Question?", "Answer", ("Document",),
                                      RetrievalMetrics(5, 1, 1, 1.0, True, 1.0), ())
    report = create_report([case_result], hybrid=True, rerank=True)
    assert report["config"]["retrieval"] == (
        "hybrid (dense + BM25 + cross-encoder order of top 20 (Xenova/ms-marco-MiniLM-L-6-v2), RRF k=60)"
    )
