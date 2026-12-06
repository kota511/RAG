import csv
from pathlib import Path

import pytest

from app.answers import ANSWER_MODEL
from benchmarks.answer_quality import (
    JUDGE_MODEL,
    Answered,
    EvalQuestion,
    Judged,
    agreement,
    answer_f1,
    eval_questions_from_rows,
    label_sample,
    run_eval,
    sample_questions,
    summarize,
    wilson_interval,
    write_label_file,
)

FLOAT = "FLOAT SELECTED: Table 2: Results."
LABEL_HEADER = ["question_id", "question", "gold_answers", "answer", "human_correct"]


def annotation(
    unanswerable: bool = False,
    spans: tuple[str, ...] = (),
    yes_no: bool | None = None,
    free: str = "",
    evidence: tuple[str, ...] = ("Some evidence paragraph.",),
) -> dict:
    return {"unanswerable": unanswerable, "extractive_spans": list(spans), "yes_no": yes_no,
            "free_form_answer": free, "evidence": list(evidence), "highlighted_evidence": []}


def row(answers: list[list[dict]], paper_id: str = "paper-1") -> dict:
    """One QASPER row (paper); answers[i] holds the annotators' answers to question i."""
    return {
        "id": paper_id,
        "title": "A Paper",
        "full_text": {"section_name": ["Results"], "paragraphs": [["Text."]]},
        "qas": {
            "question": [f"Question {i}?" for i in range(len(answers))],
            "question_id": [f"{paper_id}-q{i}" for i in range(len(answers))],
            "answers": [{"answer": annotators} for annotators in answers],
        },
    }


def question(i: int, answerable: bool = True) -> EvalQuestion:
    return EvalQuestion("p", f"q{i}", f"Question {i}?", answerable, ("gold",) if answerable else ())


def ids(questions) -> set[str]:
    return {q.question_id for q in questions}


# ---- 24.23 eval_questions_from_rows ----

def test_a_question_is_unanswerable_only_when_every_annotator_says_so_and_mixed_ones_are_skipped() -> None:
    questions = eval_questions_from_rows([row([
        [annotation(free="Yes it works")],                                           # q0: answerable
        [annotation(unanswerable=True, evidence=()), annotation(unanswerable=True, evidence=())],  # q1
        [annotation(free="A"), annotation(unanswerable=True, evidence=())],          # q2: mixed
        [annotation(unanswerable=True, evidence=()), annotation(free="B")],          # q3: mixed
    ])])
    by_id = {q.question_id: q for q in questions}
    assert set(by_id) == {"paper-1-q0", "paper-1-q1"}
    assert by_id["paper-1-q0"] == EvalQuestion("paper-1", "paper-1-q0", "Question 0?", True, ("Yes it works",))
    assert by_id["paper-1-q1"] == EvalQuestion("paper-1", "paper-1-q1", "Question 1?", False, ())


def test_a_table_or_figure_evidence_from_any_annotator_skips_the_question() -> None:
    questions = eval_questions_from_rows([row([
        [annotation(free="A", evidence=(FLOAT,))],
        [annotation(free="B"), annotation(free="C", evidence=("Text.", FLOAT))],
        [annotation(free="D")],
    ])])
    assert [q.question_id for q in questions] == ["paper-1-q2"]


def test_gold_answer_is_free_form_else_spans_else_yes_no() -> None:
    questions = eval_questions_from_rows([row([
        [annotation(free="Free text", spans=("span a", "span b"), yes_no=True)],  # free form wins
        [annotation(spans=("span a", "span b"), yes_no=False)],                  # spans win over yes/no
        [annotation(spans=("only span",))],
        [annotation(yes_no=True)],
        [annotation(yes_no=False)],
    ])])
    assert [q.gold_answers for q in questions] == [
        ("Free text",), ("span a, span b",), ("only span",), ("Yes",), ("No",),
    ]


def test_each_annotator_gives_one_gold_answer() -> None:
    [q] = eval_questions_from_rows([row([[annotation(free="First"), annotation(yes_no=False)]])])
    assert q.answerable
    assert q.gold_answers == ("First", "No")


def test_questions_of_many_papers_are_read_with_their_paper_id() -> None:
    questions = eval_questions_from_rows([
        row([[annotation(free="A")]], paper_id="alpha"),
        row([[annotation(free="B")], [annotation(free="C")]], paper_id="beta"),
    ])
    assert [(q.paper_id, q.question_id) for q in questions] == [
        ("alpha", "alpha-q0"), ("beta", "beta-q0"), ("beta", "beta-q1"),
    ]


def test_no_rows_give_no_questions() -> None:
    assert eval_questions_from_rows([]) == []


# ---- 24.24 sample_questions ----

POOL = [question(i) for i in range(20)] + [question(100 + i, answerable=False) for i in range(10)]


def test_sample_returns_the_asked_number_of_each_kind() -> None:
    sample = sample_questions(POOL, answerable=5, unanswerable=3, seed=1)
    assert len(sample) == 8
    assert sum(q.answerable for q in sample) == 5
    assert sum(not q.answerable for q in sample) == 3
    assert len(ids(sample)) == 8  # no repeats
    assert ids(sample) <= ids(POOL)
    other = sample_questions(POOL, answerable=2, unanswerable=7, seed=1)
    assert (sum(q.answerable for q in other), sum(not q.answerable for q in other)) == (2, 7)


def test_sample_returns_all_of_a_kind_when_there_are_fewer() -> None:
    sample = sample_questions(POOL, answerable=50, unanswerable=99, seed=3)
    assert ids(sample) == ids(POOL)
    assert len(sample) == 30


def test_sample_with_zero_of_a_kind_or_no_questions() -> None:
    sample = sample_questions(POOL, answerable=0, unanswerable=4, seed=1)
    assert len(sample) == 4 and not any(q.answerable for q in sample)
    assert sample_questions([], answerable=5, unanswerable=5, seed=1) == []
    assert sample_questions(POOL, answerable=0, unanswerable=0, seed=1) == []


def test_the_same_seed_gives_the_same_sample_and_other_seeds_give_other_ones() -> None:
    first = sample_questions(POOL, answerable=5, unanswerable=3, seed=7)
    assert sample_questions(POOL, answerable=5, unanswerable=3, seed=7) == first
    samples = {tuple(sorted(ids(sample_questions(POOL, answerable=5, unanswerable=3, seed=s)))) for s in range(6)}
    assert len(samples) > 1


# ---- 24.25 wilson_interval ----

def test_wilson_matches_the_known_values() -> None:
    # 80/100: centre = (0.8 + 1.96^2/200) / (1 + 1.96^2/100) = 0.8192 / 1.0384 = 0.7889;
    # half = 1.96 * sqrt(0.0016 + 0.000096) / 1.0384 = 0.0777 -> (0.711, 0.867)
    low, high = wilson_interval(80, 100)
    assert (round(low, 3), round(high, 3)) == (0.711, 0.867)
    low, high = wilson_interval(240, 300)
    assert (round(low, 3), round(high, 3)) == (0.751, 0.841)


def test_wilson_with_no_trials_is_the_whole_range() -> None:
    assert wilson_interval(0, 0) == (0.0, 1.0)


def test_wilson_at_the_edges_stays_inside_zero_and_one() -> None:
    # 0/10: low 0, high = z^2 / (n + z^2) = 3.8416 / 13.8416 = 0.2775
    low, high = wilson_interval(0, 10)
    assert low == pytest.approx(0.0, abs=1e-9)
    assert high == pytest.approx(0.2775, abs=1e-3)
    # 10/10: low = n / (n + z^2) = 10 / 13.8416 = 0.7225, high 1
    low, high = wilson_interval(10, 10)
    assert low == pytest.approx(0.7225, abs=1e-3)
    assert high == pytest.approx(1.0, abs=1e-9)


# ---- 24.26 answer_f1 ----

def test_f1_is_one_for_the_same_words_after_cleaning() -> None:
    assert answer_f1("The Cat sat.", ["cat SAT"]) == pytest.approx(1.0)
    assert answer_f1("Yes.", ["Yes"]) == pytest.approx(1.0)


def test_f1_of_partial_overlap() -> None:
    # pred "The cat sat on the mat." -> cat sat on mat (4); gold "a cat on a mat" -> cat on mat (3)
    # common 3; precision 3/4, recall 3/3 -> F1 = 2 * 0.75 * 1 / 1.75 = 6/7
    assert answer_f1("The cat sat on the mat.", ["a cat on a mat"]) == pytest.approx(6 / 7)
    # pred "red car" vs gold "blue car": common 1; P = R = 1/2 -> F1 = 0.5
    assert answer_f1("red car", ["blue car"]) == pytest.approx(0.5)


def test_f1_counts_repeated_words_by_how_often_they_occur() -> None:
    # pred "yes yes" vs gold "yes": common 1; P = 1/2, R = 1 -> F1 = 2 * 0.5 / 1.5 = 2/3
    assert answer_f1("yes yes", ["yes"]) == pytest.approx(2 / 3)


def test_f1_takes_the_best_gold_answer() -> None:
    assert answer_f1("cat sat on mat", ["a cat on a mat", "cat sat on mat", "dog"]) == pytest.approx(1.0)
    # pred "cat sat" vs gold "cat sat on mat": P = 1, R = 2/4 -> F1 = 2 * 0.5 / 1.5 = 2/3
    assert answer_f1("cat sat", ["dog", "cat sat on mat"]) == pytest.approx(2 / 3)


def test_f1_is_zero_without_shared_words_or_with_an_empty_prediction() -> None:
    assert answer_f1("completely different", ["nothing alike here"]) == 0.0
    assert answer_f1("", ["something"]) == 0.0


# ---- 24.27 run_eval ----

def fakes(answers: dict[str, Answered], verdicts: dict[str, Judged]):
    answer_calls: list[str] = []
    judge_calls: list[str] = []

    def answer_fn(q: EvalQuestion) -> Answered:
        answer_calls.append(q.question_id)
        return answers[q.question_id]

    def judge_fn(q: EvalQuestion, a: Answered) -> Judged:
        judge_calls.append(q.question_id)
        return verdicts[q.question_id]

    return answer_fn, judge_fn, answer_calls, judge_calls


def test_run_eval_makes_one_row_per_question_with_all_the_keys() -> None:
    questions = [question(0), question(1)]
    answer_fn, judge_fn, answer_calls, _ = fakes(
        {"q0": Answered("cat sat", True, ("s",)), "q1": Answered("dog", True, ("s",))},
        {"q0": Judged(True, 4, 3), "q1": Judged(False, 2, 0)},
    )
    rows = run_eval(questions, answer_fn, judge_fn)
    assert [r["question_id"] for r in rows] == ["q0", "q1"]
    assert answer_calls == ["q0", "q1"]
    for r in rows:
        assert {"question_id", "answerable", "refused", "judge_correct", "f1",
                "claims_total", "claims_supported", "answer", "gold_answers"} <= set(r)
    assert [(r["judge_correct"], r["claims_total"], r["claims_supported"]) for r in rows] == [
        (True, 4, 3), (False, 2, 0),
    ]


def test_an_answered_answerable_question_takes_its_verdict_claims_and_f1() -> None:
    q = EvalQuestion("p", "q0", "Why?", True, ("cat sat on mat", "dog"))
    answer_fn, judge_fn, _, judge_calls = fakes({"q0": Answered("The cat sat.", True, ("s",))},
                                                {"q0": Judged(True, 5, 4)})
    [r] = run_eval([q], answer_fn, judge_fn)
    assert judge_calls == ["q0"]
    assert (r["answerable"], r["refused"], r["judge_correct"]) == (True, False, True)
    assert (r["claims_total"], r["claims_supported"]) == (5, 4)
    assert r["answer"] == "The cat sat."
    assert tuple(r["gold_answers"]) == ("cat sat on mat", "dog")
    # pred "cat sat" (2) vs gold "cat sat on mat" (4): P = 1, R = 1/2 -> F1 = 2/3
    assert r["f1"] == pytest.approx(2 / 3)


def test_a_refused_answer_is_not_judged_and_scores_zero_on_an_answerable_question() -> None:
    answer_fn, judge_fn, _, judge_calls = fakes({"q0": Answered("I cannot tell.", False, ())}, {})
    [r] = run_eval([question(0)], answer_fn, judge_fn)
    assert judge_calls == []
    assert r["refused"] is True
    assert r["judge_correct"] is None
    assert (r["claims_total"], r["claims_supported"]) == (0, 0)
    assert r["f1"] == 0.0
    assert r["answer"] == "I cannot tell."


def test_a_refused_unanswerable_question_has_no_f1_and_no_judge_call() -> None:
    answer_fn, judge_fn, _, judge_calls = fakes({"q5": Answered("Not in the text.", False, ())}, {})
    [r] = run_eval([question(5, answerable=False)], answer_fn, judge_fn)
    assert judge_calls == []
    assert (r["answerable"], r["refused"], r["judge_correct"], r["f1"]) == (False, True, None, None)
    assert (r["claims_total"], r["claims_supported"]) == (0, 0)
    assert tuple(r["gold_answers"]) == ()


def test_an_unanswerable_question_that_gets_an_answer_is_judged_for_claims_only() -> None:
    answer_fn, judge_fn, _, judge_calls = fakes({"q5": Answered("It is blue.", True, ("s",))},
                                                {"q5": Judged(None, 3, 1)})
    [r] = run_eval([question(5, answerable=False)], answer_fn, judge_fn)
    assert judge_calls == ["q5"]
    assert (r["refused"], r["judge_correct"], r["f1"]) == (False, None, None)
    assert (r["claims_total"], r["claims_supported"]) == (3, 1)


def test_run_eval_with_no_questions_makes_no_calls() -> None:
    answer_fn, judge_fn, answer_calls, judge_calls = fakes({}, {})
    assert run_eval([], answer_fn, judge_fn) == []
    assert answer_calls == [] and judge_calls == []


# ---- 24.28 summarize ----

def result(qid: str, answerable: bool, refused: bool, correct: bool | None, f1: float | None,
           total: int = 0, supported: int = 0) -> dict:
    return {"question_id": qid, "answerable": answerable, "refused": refused, "judge_correct": correct,
            "f1": f1, "claims_total": total, "claims_supported": supported, "answer": "a", "gold_answers": ["g"]}


ROWS = [
    result("a1", True, False, True, 1.0, 4, 4),
    result("a2", True, False, False, 0.5, 6, 3),
    result("a3", True, True, None, 0.0),            # false refusal
    result("a4", True, True, None, 0.0),            # false refusal
    result("u1", False, True, None, None),           # right refusal
    result("u2", False, False, None, None, 10, 3),   # answered although unanswerable
    result("u3", False, True, None, None),
]


def test_summary_counts_each_rate_with_its_interval() -> None:
    s = summarize(ROWS)
    # unanswerable: 3 questions, 2 refused
    assert (s["refusal_on_unanswerable"]["count"], s["refusal_on_unanswerable"]["n"]) == (2, 3)
    assert s["refusal_on_unanswerable"]["rate"] == pytest.approx(2 / 3)
    # answerable: 4 questions, 2 refused, 1 judged correct (a refusal is not correct)
    assert (s["false_refusal_on_answerable"]["count"], s["false_refusal_on_answerable"]["n"]) == (2, 4)
    assert s["false_refusal_on_answerable"]["rate"] == pytest.approx(0.5)
    assert (s["correct_on_answerable"]["count"], s["correct_on_answerable"]["n"]) == (1, 4)
    assert s["correct_on_answerable"]["rate"] == pytest.approx(0.25)
    for key in ("refusal_on_unanswerable", "false_refusal_on_answerable", "correct_on_answerable"):
        part = s[key]
        assert (part["low"], part["high"]) == pytest.approx(wilson_interval(part["count"], part["n"]))
        assert part["low"] <= part["rate"] <= part["high"]


def test_summary_f1_is_the_mean_over_answerable_questions_only() -> None:
    # (1.0 + 0.5 + 0.0 + 0.0) / 4 = 0.375; unanswerable rows have f1 None and are left out
    assert summarize(ROWS)["answer_f1"] == pytest.approx(0.375)


def test_summary_faithfulness_is_supported_over_all_claims_of_answers_not_refused() -> None:
    # (4 + 3 + 3) / (4 + 6 + 10) = 10 / 20 = 0.5
    assert summarize(ROWS)["faithfulness"] == pytest.approx(0.5)
    # (1 + 1) / (2 + 6) = 0.25: claims are pooled, not averaged per answer (that would give 0.333)
    pooled = summarize([result("a", True, False, True, 1.0, 2, 1), result("b", True, False, False, 0.0, 6, 1)])
    assert pooled["faithfulness"] == pytest.approx(0.25)


def test_summary_faithfulness_is_none_without_claims() -> None:
    assert summarize([result("a", True, True, None, 0.0)])["faithfulness"] is None


def test_summary_with_no_rows_has_no_rates() -> None:
    s = summarize([])
    for key in ("refusal_on_unanswerable", "false_refusal_on_answerable", "correct_on_answerable"):
        assert (s[key]["count"], s[key]["n"], s[key]["rate"]) == (0, 0, None)
    assert s["faithfulness"] is None


def test_summary_with_only_answerable_questions_has_n_zero_for_unanswerable() -> None:
    s = summarize([result("a", True, False, True, 1.0, 1, 1)])
    assert (s["refusal_on_unanswerable"]["n"], s["refusal_on_unanswerable"]["rate"]) == (0, None)
    assert s["correct_on_answerable"]["rate"] == pytest.approx(1.0)


# ---- 24.29 label_sample, write_label_file, agreement ----

def judged_rows(correct: int, wrong: int, refused: int = 0, unanswerable: int = 0) -> list[dict]:
    rows = [{**result(f"c{i}", True, False, True, 1.0), "question": f"Q c{i}?"} for i in range(correct)]
    rows += [{**result(f"w{i}", True, False, False, 0.0), "question": f"Q w{i}?"} for i in range(wrong)]
    rows += [{**result(f"r{i}", True, True, None, 0.0), "question": f"Q r{i}?"} for i in range(refused)]
    rows += [{**result(f"u{i}", False, False, None, None), "question": f"Q u{i}?"} for i in range(unanswerable)]
    return rows


def test_label_sample_takes_half_judged_correct_and_half_judged_wrong() -> None:
    sample = label_sample(judged_rows(10, 10), count=6, seed=1)
    assert len(sample) == 6
    assert sum(r["question_id"].startswith("c") for r in sample) == 3
    assert sum(r["question_id"].startswith("w") for r in sample) == 3
    other = label_sample(judged_rows(10, 10), count=4, seed=1)
    assert sum(r["question_id"].startswith("c") for r in other) == 2
    assert sum(r["question_id"].startswith("w") for r in other) == 2


def test_label_sample_never_picks_a_row_without_a_verdict() -> None:
    sample = label_sample(judged_rows(3, 3, refused=5, unanswerable=5), count=6, seed=2)
    assert {r["question_id"] for r in sample} == {"c0", "c1", "c2", "w0", "w1", "w2"}
    assert label_sample(judged_rows(0, 0, refused=4, unanswerable=4), count=4, seed=2) == []


def test_label_sample_keeps_the_wrong_ones_when_there_are_few() -> None:
    sample = label_sample(judged_rows(10, 1), count=4, seed=3)
    assert "w0" in {r["question_id"] for r in sample}
    assert len(sample) <= 4
    assert len({r["question_id"] for r in sample}) == len(sample)


def test_label_sample_with_fewer_rows_than_asked_returns_all_of_them() -> None:
    sample = label_sample(judged_rows(2, 1), count=10, seed=3)
    assert {r["question_id"] for r in sample} == {"c0", "c1", "w0"}


def test_label_sample_is_the_same_for_the_same_seed_and_differs_for_others() -> None:
    rows = judged_rows(20, 20)
    first = label_sample(rows, count=6, seed=5)
    assert label_sample(rows, count=6, seed=5) == first
    picks = {tuple(sorted(r["question_id"] for r in label_sample(rows, count=6, seed=s))) for s in range(6)}
    assert len(picks) > 1


def read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def test_label_file_has_the_columns_and_an_empty_human_column(tmp_path: Path) -> None:
    sample = [
        {**result("c0", True, False, True, 1.0), "question": "What is it?", "answer": "A cat.",
         "gold_answers": ["cat", "a feline"]},
        {**result("w0", True, False, False, 0.0), "question": "Why?", "answer": "Because", "gold_answers": ["rain"]},
    ]
    path = tmp_path / "labels.csv"
    write_label_file(sample, path)
    header, rows = read_csv(path)
    assert header == LABEL_HEADER
    assert rows == [
        {"question_id": "c0", "question": "What is it?", "gold_answers": "cat | a feline",
         "answer": "A cat.", "human_correct": ""},
        {"question_id": "w0", "question": "Why?", "gold_answers": "rain", "answer": "Because", "human_correct": ""},
    ]


def test_label_file_never_holds_the_judge_verdict(tmp_path: Path) -> None:
    sample = [
        {**result("x1", True, False, True, 1.0), "question": "Q one?", "answer": "alpha", "gold_answers": ["g1"]},
        {**result("x2", True, False, False, 0.25), "question": "Q two?", "answer": "beta", "gold_answers": ["g2"]},
    ]
    path = tmp_path / "labels.csv"
    write_label_file(sample, path)
    text = path.read_text(encoding="utf-8")
    assert "judge" not in text.lower()
    assert "True" not in text and "False" not in text
    assert "0.25" not in text
    _, rows = read_csv(path)
    assert all(set(r) == set(LABEL_HEADER) for r in rows)


def test_label_file_keeps_commas_quotes_and_new_lines_in_text(tmp_path: Path) -> None:
    sample = [{**result("q", True, False, True, 1.0), "question": 'Is "x", or y?\nSecond line.',
               "answer": "one, two\nthree", "gold_answers": ["a, b"]}]
    path = tmp_path / "labels.csv"
    write_label_file(sample, path)
    [r] = read_csv(path)[1]
    assert r["question"] == 'Is "x", or y?\nSecond line.'
    assert r["answer"] == "one, two\nthree"
    assert r["gold_answers"] == "a, b"


def test_label_file_for_an_empty_sample_holds_only_the_header(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    write_label_file([], path)
    header, rows = read_csv(path)
    assert header == LABEL_HEADER
    assert rows == []


def agreement_rows(n: int) -> list[dict]:
    """n rows; the judge says correct for even numbers, wrong for odd ones."""
    return [result(f"r{i}", True, False, i % 2 == 0, 1.0) for i in range(n)]


def test_agreement_counts_rows_where_the_human_and_the_judge_say_the_same() -> None:
    rows = agreement_rows(4)  # r0 True, r1 False, r2 True, r3 False
    got = agreement(rows, {"r0": "1", "r1": "0", "r2": "0", "r3": "1"})
    assert (got["agree"], got["n"]) == (2, 4)  # r0 and r1 agree
    assert got["rate"] == pytest.approx(0.5)
    assert (got["low"], got["high"]) == pytest.approx(wilson_interval(2, 4))
    full = agreement(rows, {"r0": "1", "r1": "0", "r2": "1", "r3": "0"})
    assert (full["agree"], full["n"], full["rate"]) == (4, 4, pytest.approx(1.0))


def test_agreement_does_not_count_blank_labels() -> None:
    got = agreement(agreement_rows(4), {"r0": "1", "r1": "", "r2": "", "r3": "1"})
    assert (got["agree"], got["n"]) == (1, 2)  # r0 agrees, r3 does not
    assert got["rate"] == pytest.approx(0.5)


def test_agreement_with_no_marks_has_n_zero() -> None:
    got = agreement(agreement_rows(3), {"r0": "", "r1": "", "r2": ""})
    assert (got["agree"], got["n"], got["rate"]) == (0, 0, None)
    assert agreement(agreement_rows(3), {})["n"] == 0


def test_agreement_gives_the_wilson_interval_of_the_known_case() -> None:
    rows = agreement_rows(100)
    labels = {f"r{i}": ("1" if i % 2 == 0 else "0") for i in range(100)}
    for i in range(0, 40, 2):  # flip 20 labels: 80 agree out of 100
        labels[f"r{i}"] = "0"
    got = agreement(rows, labels)
    assert (got["agree"], got["n"]) == (80, 100)
    assert (round(got["low"], 3), round(got["high"], 3)) == (0.711, 0.867)


# ---- 24.30 (the part that needs no run) ----

def test_the_judge_is_not_the_answer_model() -> None:
    assert isinstance(JUDGE_MODEL, str) and JUDGE_MODEL
    assert JUDGE_MODEL != ANSWER_MODEL
