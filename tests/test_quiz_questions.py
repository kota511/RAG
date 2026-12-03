from app.answers import AnswerSource
from app.quiz import GeneratedQuiz, QuizQuestion
from benchmarks.hotpotqa_dataset import BenchmarkDocument, HotpotQACase
from benchmarks.quiz_questions import (
    QuestionVerdict,
    QuizCase,
    QuizVerdict,
    build_quiz_cases,
    run_quizzes,
    summarize_quizzes,
)


def hotpot_case(number: int) -> HotpotQACase:
    return HotpotQACase(
        dataset_id=f"id{number}",
        question="unused",
        answer="unused",
        documents=(
            BenchmarkDocument("Paris", ("Paris is the capital of France.", "It is on the Seine.")),
            BenchmarkDocument("Rome", ("Rome is the capital of Italy.",)),
        ),
        supporting_document_titles=("Paris",),
    )


# Every check passes (good) or every check fails (not good), so the test does
# not depend on the exact rule in is_good_question.
GOOD = dict(stands_alone=True, answerable=True, one_clear_answer=True, key_idea=True,
            thinking="understand", repeats_earlier=False)
BAD = dict(stands_alone=False, answerable=False, one_clear_answer=False, key_idea=False,
           thinking="recall", repeats_earlier=True)

CASE = QuizCase("id1", (
    AnswerSource(chunk_id="c0", text="Paris: Paris is the capital of France."),
    AnswerSource(chunk_id="c1", text="Rome: Rome is the capital of Italy."),
))


def test_each_document_becomes_one_titled_chunk():
    [case] = build_quiz_cases([hotpot_case(1)])

    assert case.dataset_id == "id1"
    assert [s.chunk_id for s in case.sources] == ["c0", "c1"]
    assert case.sources[0].text == "Paris: Paris is the capital of France. It is on the Seine."


def test_run_scores_free_checks_and_judge_verdicts():
    quiz = GeneratedQuiz(questions=[
        QuizQuestion(question="What is the capital of France?", chunk_id="c0", quote="capital of France"),
        QuizQuestion(question="Which city is Italy's capital?", chunk_id="c1", quote="not in the chunk"),
        QuizQuestion(question="Made-up chunk?", chunk_id="c9", quote="x"),
    ])
    judged = []

    def judge(questions):
        judged.append(questions)
        return QuizVerdict(questions=[QuestionVerdict(number=1, **GOOD),
                                      QuestionVerdict(number=2, **BAD)])

    rows, errors = run_quizzes([CASE], lambda sources, count: quiz, judge, count=3)

    assert errors == 0
    assert [(r["chunk_valid"], r["quote_found"]) for r in rows] == [(True, True), (True, False), (False, False)]
    # The judge sees the question and its chunk text, nothing about the prompt.
    assert judged[0][0] == {"number": 1, "question": "What is the capital of France?",
                            "source_text": "Paris: Paris is the capital of France."}
    assert judged[0][2]["source_text"] == ""  # unknown chunk ID
    assert [r["good"] for r in rows] == [True, False, False]  # question 3 got no verdict
    assert rows[2]["stands_alone"] is None


def test_failed_calls_are_counted_and_the_run_goes_on():
    def broken(*_):
        raise RuntimeError("API down")

    rows, errors = run_quizzes([CASE, CASE], broken, broken, count=2)
    assert (rows, errors) == ([], 2)

    quiz = GeneratedQuiz(questions=[QuizQuestion(question="Q?", chunk_id="c0", quote="Paris")])
    rows, errors = run_quizzes([CASE], lambda *_: quiz, broken, count=1)
    assert errors == 1 and rows[0]["good"] is False and rows[0]["answerable"] is None


def test_summary_rates():
    def row(dataset_id, chunk_id, good, verdict):
        return {"dataset_id": dataset_id, "chunk_id": chunk_id, "chunk_valid": True,
                "quote_found": good, "good": good, **verdict}

    rows = [row("a", "c0", True, GOOD), row("a", "c0", False, BAD),
            row("b", "c1", True, GOOD),
            row("b", "c2", False, dict.fromkeys(GOOD))]  # judge failed for this one

    summary = summarize_quizzes(rows, quiz_count=2, count=3)

    assert summary["requested_questions"] == 6
    assert summary["question_count"] == 4
    assert summary["good_share"] == 2 / 6  # missing questions count as not good
    assert summary["quote_found"] == 2 / 4
    assert summary["distinct_chunk_share"] == (1 / 2 + 2 / 2) / 2  # per quiz, then averaged
    assert summary["judged_count"] == 3
    assert summary["stands_alone"] == 2 / 3
    assert summary["beyond_recall"] == 2 / 3
    assert summary["repeats_earlier"] == 1 / 3
