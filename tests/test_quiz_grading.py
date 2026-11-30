import pytest

from benchmarks.hotpotqa_dataset import BenchmarkDocument, HotpotQACase
from benchmarks.quiz_grading import (
    GradingCase,
    build_grading_cases,
    summarize_grading,
)


def make_case(
    number: int,
    answer: str,
    documents: tuple[BenchmarkDocument, ...] | None = None,
    supporting: tuple[str, ...] | None = None,
) -> HotpotQACase:
    if documents is None:
        documents = (
            BenchmarkDocument(f"Doc{number}A", (f"A{number} one.", f"A{number} two.")),
            BenchmarkDocument(f"Doc{number}B", (f"B{number} one.",)),
        )
    if supporting is None:
        supporting = (f"Doc{number}B",)
    return HotpotQACase(
        dataset_id=f"id{number}",
        question=f"Question {number}?",
        answer=answer,
        documents=documents,
        supporting_document_titles=supporting,
    )


def grading_case(expected: int) -> GradingCase:
    return GradingCase(
        dataset_id="x",
        question="q",
        source_text="s",
        answer="a",
        expected_score=expected,
    )


# Criterion 11.1 / 11.3: case building.


def test_builds_correct_and_wrong_case_for_each_case() -> None:
    cases = [make_case(0, "Paris"), make_case(1, "Rome"), make_case(2, "Oslo")]

    result = build_grading_cases(cases)

    assert result == [
        GradingCase("id0", "Question 0?", "B0 one.", "Paris", 2),
        GradingCase("id0", "Question 0?", "B0 one.", "Rome", 0),
        GradingCase("id1", "Question 1?", "B1 one.", "Rome", 2),
        GradingCase("id1", "Question 1?", "B1 one.", "Oslo", 0),
        GradingCase("id2", "Question 2?", "B2 one.", "Oslo", 2),
        GradingCase("id2", "Question 2?", "B2 one.", "Paris", 0),
    ]


def test_wrong_answer_wraps_round_to_first_case() -> None:
    cases = [make_case(0, "Paris"), make_case(1, "Rome")]

    result = build_grading_cases(cases)

    wrong = [case for case in result if case.expected_score == 0]
    assert [(case.dataset_id, case.answer) for case in wrong] == [
        ("id0", "Rome"),
        ("id1", "Paris"),
    ]


def test_source_text_joins_supporting_sentences_in_document_order() -> None:
    documents = (
        BenchmarkDocument("First", ("F1.", "F2.")),
        BenchmarkDocument("Distractor", ("D1.",)),
        BenchmarkDocument("Third", ("T1.", "T2.")),
    )
    # Supporting titles are listed in a different order than the documents.
    cases = [
        make_case(0, "Paris", documents, ("Third", "First")),
        make_case(1, "Rome"),
    ]

    result = build_grading_cases(cases)

    assert result[0].source_text == "F1. F2. T1. T2."
    assert result[1].source_text == "F1. F2. T1. T2."


def test_source_text_excludes_distractor_documents() -> None:
    result = build_grading_cases([make_case(0, "Paris"), make_case(1, "Rome")])

    assert "A0" not in result[0].source_text
    assert "A1" not in result[2].source_text


@pytest.mark.parametrize(
    "next_answer", ["paris", "  Paris  ", "PARIS", "Paris"]
)
def test_skips_wrong_case_when_next_answer_matches(next_answer: str) -> None:
    cases = [
        make_case(0, "Paris"),
        make_case(1, next_answer),
        make_case(2, "Oslo"),
    ]

    result = build_grading_cases(cases)

    assert [(c.dataset_id, c.answer, c.expected_score) for c in result] == [
        ("id0", "Paris", 2),
        ("id1", next_answer, 2),
        ("id1", "Oslo", 0),
        ("id2", "Oslo", 2),
        ("id2", "Paris", 0),
    ]


def test_no_cases_is_an_error() -> None:
    with pytest.raises(ValueError):
        build_grading_cases([])


def test_one_case_is_an_error() -> None:
    with pytest.raises(ValueError):
        build_grading_cases([make_case(0, "Paris")])


# Criterion 11.2 / 11.3: summary.


def test_summary_matches_worked_example() -> None:
    cases = [
        grading_case(2),
        grading_case(0),
        grading_case(2),
        grading_case(0),
    ]
    # First correct-answer case right, second wrong (scored 1).
    # Both wrong-answer cases right.
    summary = summarize_grading(cases, [2, 0, 1, 0])

    assert summary == {
        "case_count": 4,
        "correct_answer_accuracy": 0.5,
        "wrong_answer_accuracy": 1.0,
        "overall_accuracy": 0.75,
    }


def test_summary_when_every_grade_is_wrong() -> None:
    cases = [grading_case(2), grading_case(0), grading_case(2), grading_case(0)]

    summary = summarize_grading(cases, [0, 2, 1, 1])

    assert summary == {
        "case_count": 4,
        "correct_answer_accuracy": 0.0,
        "wrong_answer_accuracy": 0.0,
        "overall_accuracy": 0.0,
    }


def test_summary_with_uneven_groups() -> None:
    # 1 correct-answer case (right), 3 wrong-answer cases (1 right).
    cases = [grading_case(2), grading_case(0), grading_case(0), grading_case(0)]

    summary = summarize_grading(cases, [2, 0, 1, 2])

    assert summary["case_count"] == 4
    assert summary["correct_answer_accuracy"] == 1.0
    assert summary["wrong_answer_accuracy"] == pytest.approx(1 / 3)
    assert summary["overall_accuracy"] == 0.5


def test_summary_does_not_give_partial_credit() -> None:
    summary = summarize_grading([grading_case(2), grading_case(0)], [1, 1])

    assert summary["overall_accuracy"] == 0.0


@pytest.mark.parametrize("scores", [[], [2], [2, 0, 0]])
def test_summary_rejects_different_lengths(scores: list[int]) -> None:
    with pytest.raises(ValueError):
        summarize_grading([grading_case(2), grading_case(0)], scores)
