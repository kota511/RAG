import argparse
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.answers import ANSWER_MODEL
from app.quiz import GradeResult, grade_answer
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
    scores: list[int | None],
) -> dict[str, float | None]:
    if len(cases) != len(scores):
        raise ValueError("cases and scores must have the same length")

    # A failed grade (None) counts as wrong. An empty group has no accuracy (None).
    def accuracy(expected: int | None) -> float | None:
        pairs = [
            score == case.expected_score
            for case, score in zip(cases, scores)
            if expected is None or case.expected_score == expected
        ]
        return sum(pairs) / len(pairs) if pairs else None

    return {
        "case_count": len(cases),
        "correct_answer_accuracy": accuracy(2),
        "wrong_answer_accuracy": accuracy(0),
        "overall_accuracy": accuracy(None),
    }


def run_grading(
    cases: list[GradingCase],
    grade: Callable[[GradingCase], GradeResult | None],
) -> tuple[list[int | None], int]:
    """Grades every case; a failed grade is None, counted as an error, and the run goes on."""
    scores: list[int | None] = []
    for index, case in enumerate(cases, start=1):
        try:
            result = grade(case)
        except Exception as error:
            print(f"Grading failed for {case.dataset_id}: {type(error).__name__}")
            result = None
        score = None if result is None else result.score
        scores.append(score)
        print(
            f"[{index}/{len(cases)}] {case.dataset_id}: "
            f"expected={case.expected_score}, got={score}"
        )
    return scores, scores.count(None)


def build_report(
    hotpot_cases: list[HotpotQACase],
    grading_cases: list[GradingCase],
    scores: list[int | None],
    error_count: int,
) -> dict:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "dataset_revision": DATASET_REVISION,
            "selection_seed": DEFAULT_SELECTION_SEED,
            "grader_model": ANSWER_MODEL,
        },
        "hotpotqa_case_count": len(hotpot_cases),
        "grading_case_count": len(grading_cases),
        "error_count": error_count,
        "summary": summarize_grading(grading_cases, scores),
        "cases": [
            asdict(case) | {"score": score}
            for case, score in zip(grading_cases, scores)
        ],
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

    hotpot_cases = load_hotpotqa_cases(count=args.count)
    cases = build_grading_cases(hotpot_cases)
    scores, error_count = run_grading(
        cases, lambda case: grade_answer(case.question, case.source_text, case.answer)
    )
    report = build_report(hotpot_cases, cases, scores, error_count)

    def percent(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.1%}"

    summary = report["summary"]
    print(
        f"Over {summary['case_count']} grading case(s) from {len(hotpot_cases)} HotpotQA "
        f"case(s), {error_count} error(s): "
        f"correct answers={percent(summary['correct_answer_accuracy'])}, "
        f"wrong answers={percent(summary['wrong_answer_accuracy'])}, "
        f"overall={percent(summary['overall_accuracy'])}"
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Saved detailed results to {args.output}")


if __name__ == "__main__":
    main()
