import argparse
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.answers import ANSWER_MODEL
from app.quiz import grade_answer
from benchmarks.hotpotqa_dataset import (
    DATASET_REVISION,
    DEFAULT_SELECTION_SEED,
    HotpotQACase,
    load_hotpotqa_cases,
)


@dataclass(frozen=True)
class GradingCase:
    dataset_id: str
    question: str
    source_text: str
    answer: str
    expected_score: int


def normalize(answer: str) -> str:
    return answer.strip().casefold()


def build_grading_cases(cases: list[HotpotQACase]) -> list[GradingCase]:
    """Per case: the gold answer (expect 2), then the next case's answer (expect 0)."""
    if len(cases) < 2:
        raise ValueError("at least two cases are needed")

    grading_cases = []
    for index, case in enumerate(cases):
        source_text = " ".join(
            sentence
            for document in case.documents
            if document.title in case.supporting_document_titles
            for sentence in document.sentences
        )

        def grading_case(answer: str, expected_score: int) -> GradingCase:
            return GradingCase(
                case.dataset_id, case.question, source_text, answer, expected_score
            )

        grading_cases.append(grading_case(case.answer, 2))
        other = cases[(index + 1) % len(cases)]
        # A wrong-answer case is meaningless if both answers are the same.
        if normalize(other.answer) != normalize(case.answer):
            grading_cases.append(grading_case(other.answer, 0))
    return grading_cases


def summarize_grading(
    cases: list[GradingCase],
    scores: list[int],
) -> dict[str, float]:
    if len(cases) != len(scores):
        raise ValueError("cases and scores must have the same length")

    def accuracy(expected: int | None) -> float:
        pairs = [
            score == case.expected_score
            for case, score in zip(cases, scores)
            if expected is None or case.expected_score == expected
        ]
        return sum(pairs) / len(pairs) if pairs else 0.0

    return {
        "case_count": len(cases),
        "correct_answer_accuracy": accuracy(2),
        "wrong_answer_accuracy": accuracy(0),
        "overall_accuracy": accuracy(None),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check the answer grader against HotpotQA gold answers."
    )
    parser.add_argument(
        "--count",
        type=int,
        default=50,
        help="Number of HotpotQA cases (default: %(default)s); each gives one or two grader calls.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("benchmark_results/quiz_grading.json"),
        help="JSON output path.",
    )
    args = parser.parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit(
            "OPENAI_API_KEY is required. Run with '--env-file .env'."
        )

    cases = build_grading_cases(load_hotpotqa_cases(count=args.count))
    scores = []
    for index, case in enumerate(cases, start=1):
        result = grade_answer(case.question, case.source_text, case.answer)
        if result is None:
            raise SystemExit(f"Grader returned no result for {case.dataset_id}")
        scores.append(result.score)
        print(
            f"[{index}/{len(cases)}] {case.dataset_id}: "
            f"expected={case.expected_score}, got={result.score}"
        )

    summary = summarize_grading(cases, scores)
    print(
        f"Over {summary['case_count']} grading case(s): "
        f"correct answers={summary['correct_answer_accuracy']:.1%}, "
        f"wrong answers={summary['wrong_answer_accuracy']:.1%}, "
        f"overall={summary['overall_accuracy']:.1%}"
    )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "dataset_revision": DATASET_REVISION,
            "selection_seed": DEFAULT_SELECTION_SEED,
            "case_count": args.count,
            "grader_model": ANSWER_MODEL,
        },
        "summary": summary,
        "cases": [
            asdict(case) | {"score": score}
            for case, score in zip(cases, scores)
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Saved detailed results to {args.output}")


if __name__ == "__main__":
    main()
