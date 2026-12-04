"""QASPER search benchmark: real questions about long research papers.

QASPER (Dasigi et al., 2021, CC BY 4.0) has questions that readers wrote about
NLP papers; other experts answered them and marked the paragraphs that are the
evidence. This benchmark cuts each paper into parts with the app's chunking,
searches for each question, and checks whether the top 5 parts hold evidence.

Run: uv run --env-file .env python -m benchmarks.qasper_retrieval
Cost: one embedding call per paper (about 1.7M tokens for all 281 papers).
"""
import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.documents import CHUNK_OVERLAP, DEFAULT_CHUNK_SIZE, chunk_pages, chunk_text
from openai import OpenAI

from app.embeddings import EMBEDDING_MODEL, create_embeddings
from app.rerank import RERANK_MODEL, rerank_scores
from app.vector_store import EMBEDDING_SIZE
from benchmarks.hotpotqa_retrieval import EmbeddingFunction, search_texts

# The Parquet copy that Hugging Face made of the dataset, pinned to one commit.
DATASET_REPOSITORY = "allenai/qasper"
DATASET_REVISION = "06806e4608976fc2fac0a090ac425d5b2b29caf4"  # refs/convert/parquet
DATASET_FILE_PATH = "qasper/validation/0000.parquet"
DATASET_URL = f"https://huggingface.co/datasets/{DATASET_REPOSITORY}/resolve/{DATASET_REVISION}/{DATASET_FILE_PATH}"
# Shorter sentences ("See Table 2.") are too common to show that a part holds the paragraph.
MIN_SENTENCE_LENGTH = 30


@dataclass(frozen=True)
class QasperQuestion:
    question_id: str
    question: str
    evidence_sets: tuple[tuple[str, ...], ...]  # one set of evidence paragraphs per annotator


@dataclass(frozen=True)
class QasperPaper:
    paper_id: str
    title: str
    sections: tuple[tuple[str, tuple[str, ...]], ...]  # (section name, paragraphs)
    questions: tuple[QasperQuestion, ...]

    @property
    def text(self) -> str:
        lines = [self.title] + [line for name, paragraphs in self.sections for line in (name, *paragraphs)]
        return "\n".join(line for line in lines if line)


def papers_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[QasperPaper]:
    papers = []
    for row in rows:
        sections = tuple(
            (name or "", tuple(paragraphs))
            for name, paragraphs in zip(row["full_text"]["section_name"], row["full_text"]["paragraphs"])
        )
        questions = []
        qas = row["qas"]
        for question_id, question, answers in zip(qas["question_id"], qas["question"], qas["answers"]):
            # Unanswerable answers and evidence that is a table or figure cannot be found in the text.
            evidence_sets = tuple(
                evidence
                for annotation in answers["answer"]
                if not annotation["unanswerable"]
                and (evidence := tuple(p for p in annotation["evidence"] if not p.startswith("FLOAT SELECTED")))
            )
            if evidence_sets:
                questions.append(QasperQuestion(question_id, question, evidence_sets))
        papers.append(QasperPaper(row["id"], row["title"], sections, tuple(questions)))
    return papers


def normalized(text: str) -> str:
    return " ".join(text.split())


def holds_evidence(part: str, paragraph: str) -> bool:
    """True if the part contains one whole sentence (30+ characters) of the evidence paragraph."""
    part = normalized(part)
    return any(
        len(sentence) >= MIN_SENTENCE_LENGTH and sentence in part
        for sentence in (normalized(s) for s in re.split(r"(?<=[.!?])\s+", paragraph))
    )


def score_question(retrieved: list[str], evidence_sets: tuple[tuple[str, ...], ...]) -> tuple[int | None, float]:
    """Rank of the first part with any evidence, and the evidence recall of the best annotator."""
    paragraphs = {paragraph for evidence in evidence_sets for paragraph in evidence}
    hit_rank = next(
        (rank for rank, part in enumerate(retrieved, start=1)
         if any(holds_evidence(part, paragraph) for paragraph in paragraphs)),
        None,
    )
    recall = max(
        sum(any(holds_evidence(part, paragraph) for part in retrieved) for paragraph in evidence) / len(evidence)
        for evidence in evidence_sets
    )
    return hit_rank, recall


def paper_parts(paper: QasperPaper, headers: bool = False) -> list[str]:
    """The paper cut as the app cuts a text. With headers, it is cut by section as the app cuts
    PDF pages, and each part starts with "title – section" (the section where it starts)."""
    if not headers:
        return chunk_text(paper.text, overlap=CHUNK_OVERLAP)
    pieces = chunk_pages(["\n".join(paragraphs) for _, paragraphs in paper.sections], overlap=CHUNK_OVERLAP)
    return [f"{paper.title} – {paper.sections[number - 1][0]}\n{part}" for part, number in pieces]


def openai_embeddings(model: str) -> EmbeddingFunction:
    """Vectors from another OpenAI embedding model, shortened to the app's size (EMBEDDING_SIZE)."""
    def embed(texts: list[str]) -> list[list[float]]:
        response = OpenAI().embeddings.create(model=model, input=texts, dimensions=EMBEDDING_SIZE)
        return [item.embedding for item in sorted(response.data, key=lambda item: item.index)]

    return embed


def evaluate_paper(
    paper: QasperPaper,
    embedding_function: EmbeddingFunction,
    modes: Mapping[str, Mapping[str, Any]],
    headers: bool = False,
) -> list[dict[str, Any]]:
    """One result per mode and question. The parts and questions are embedded once, in one call.

    Each mode gives the search options, for example {"limit": 8, "hybrid": True}.
    """
    parts = paper_parts(paper, headers)
    embeddings = embedding_function(parts + [question.question for question in paper.questions])
    results = []
    for mode, options in modes.items():
        for question, question_embedding in zip(paper.questions, embeddings[len(parts):]):
            ranked = search_texts(question.question, question_embedding, parts, embeddings[:len(parts)], **options)
            hit_rank, recall = score_question([parts[index] for index, _ in ranked], question.evidence_sets)
            results.append({
                "mode": mode, "paper_id": paper.paper_id, "question_id": question.question_id,
                "hit_rank": hit_rank, "evidence_recall": recall, "parts": len(ranked),
            })
    return results


def aggregate(results: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    by_mode = defaultdict(list)
    for result in results:
        by_mode[result["mode"]].append(result)
    return {
        mode: {
            "questions": len(items),
            "hit": round(sum(item["hit_rank"] is not None for item in items) / len(items), 3),
            "mrr": round(sum(1 / item["hit_rank"] for item in items if item["hit_rank"]) / len(items), 3),
            "evidence_recall": round(sum(item["evidence_recall"] for item in items) / len(items), 3),
            "mean_parts": round(sum(item["parts"] for item in items) / len(items), 2),
        }
        for mode, items in by_mode.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--papers", type=int, default=None, help="Only the first N papers (default: all 281).")
    parser.add_argument("--headers", action="store_true", help='Cut by section; each part starts with "title – section".')
    parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    parser.add_argument("--min-scores", type=float, nargs="*", default=[],
                        help="Also try top 8 with these re-ranker score floors.")
    parser.add_argument("--output", type=Path, default=Path("benchmark_results/qasper_retrieval.json"))
    args = parser.parse_args()

    from datasets import load_dataset  # benchmark dependency group

    rows = load_dataset("parquet", data_files={"validation": DATASET_URL}, split="validation")
    papers = [paper for paper in papers_from_rows(rows) if paper.questions][: args.papers]
    # Each floor reads the same 20 candidates, so the scores are kept instead of computed again.
    scores_of = cache(lambda question, texts: rerank_scores(question, list(texts)))
    vote = {"hybrid": True, "rerank_function": lambda question, texts: scores_of(question, tuple(texts))}
    modes = {
        "dense@5": {"limit": 5},
        "hybrid@5": {"limit": 5, "hybrid": True},
        "hybrid_rerank_vote@5": {"limit": 5, **vote},
        "hybrid_rerank_vote@8": {"limit": 8, **vote},
        **{f"hybrid_rerank_vote@8_min{floor:g}": {"limit": 8, "min_rerank_score": floor, **vote}
           for floor in args.min_scores},
    }
    embed = create_embeddings if args.embedding_model == EMBEDDING_MODEL else openai_embeddings(args.embedding_model)
    results = []
    for number, paper in enumerate(papers, start=1):
        results += evaluate_paper(paper, embed, modes, args.headers)
        print(f"[{number}/{len(papers)}] {paper.paper_id}", flush=True)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "dataset": f"{DATASET_REPOSITORY}@{DATASET_REVISION}/{DATASET_FILE_PATH}",
            "papers": len(papers),
            "embedding_model": args.embedding_model,
            "rerank_model": RERANK_MODEL,
            "chunk_size": DEFAULT_CHUNK_SIZE,
            "chunk_overlap": CHUNK_OVERLAP,
            "headers": args.headers,
            "evidence_match": f"a part holds a whole evidence sentence of {MIN_SENTENCE_LENGTH}+ characters",
        },
        "aggregate": aggregate(results),
        "questions": results,
    }
    print(json.dumps(report["aggregate"], indent=2))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
