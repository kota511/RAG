import pytest

from app.vector_store import EMBEDDING_SIZE
from benchmarks.qasper_retrieval import (
    evaluate_paper,
    holds_evidence,
    paper_parts,
    papers_from_rows,
    score_question,
)

EVIDENCE = "Our model beats the baseline by four points on the test set."


def answer(evidence: list[str], unanswerable: bool = False) -> dict:
    return {"unanswerable": unanswerable, "extractive_spans": [], "yes_no": None,
            "free_form_answer": "", "evidence": evidence, "highlighted_evidence": []}


def row(answers: list[list[dict]]) -> dict:
    """One QASPER row (paper); answers[i] holds the annotators' answers to question i."""
    return {
        "id": "paper-1",
        "title": "A Paper",
        "full_text": {"section_name": ["Results"], "paragraphs": [[EVIDENCE, "We also tried a smaller model here."]]},
        "qas": {
            "question": [f"Question {i}?" for i in range(len(answers))],
            "question_id": [f"q{i}" for i in range(len(answers))],
            "answers": [{"answer": annotators} for annotators in answers],
        },
    }


def test_questions_without_text_evidence_are_skipped() -> None:
    [paper] = papers_from_rows([row([
        [answer([EVIDENCE])],
        [answer([], unanswerable=True)],
        [answer(["FLOAT SELECTED: Table 2: Results."])],  # a table: not in the text
    ])])
    assert [question.question_id for question in paper.questions] == ["q0"]
    assert paper.questions[0].evidence_sets == ((EVIDENCE,),)
    assert paper.text == "A Paper\nResults\n" + EVIDENCE + "\nWe also tried a smaller model here."


def test_a_part_holds_evidence_when_it_has_one_of_its_sentences() -> None:
    assert holds_evidence("Intro text. Our model beats the baseline   by four points\non the test set.", EVIDENCE)
    # Shared words, but no whole sentence of 30+ characters.
    assert not holds_evidence("Our model beats the baseline.", EVIDENCE)


def test_score_uses_the_first_hit_and_the_best_annotator() -> None:
    other = "A second paragraph that one annotator also marked as evidence."
    retrieved = ["Nothing useful.", other, EVIDENCE]
    rank, recall = score_question(retrieved, ((EVIDENCE, "Not retrieved at all, a long enough sentence."), (other,)))
    assert rank == 2
    assert recall == 1.0  # the second annotator's only paragraph was found


def test_evaluate_paper_runs_each_mode_with_one_embedding_call() -> None:
    [paper] = papers_from_rows([row([[answer([EVIDENCE])]])])
    calls = []

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]

    results = evaluate_paper(paper, embed, modes={"dense@5": {"limit": 5}, "hybrid@8": {"limit": 8, "hybrid": True}})

    assert len(calls) == 1
    assert [(result["mode"], result["question_id"], result["hit_rank"]) for result in results] == [
        ("dense@5", "q0", 1), ("hybrid@8", "q0", 1),
    ]
    assert results[0]["evidence_recall"] == pytest.approx(1.0)
    assert results[0]["parts"] == 1  # the paper is one part, so one part was returned


def test_headers_put_the_title_and_section_before_each_part() -> None:
    [paper] = papers_from_rows([{
        **row([]),
        "full_text": {"section_name": ["Intro", "Results"], "paragraphs": [["Short intro."], ["x" * 600]]},
    }])
    # "Short intro." is under half a part, so it goes on into Results, as PDF pages do in the app.
    assert paper_parts(paper, headers=True) == ["A Paper – Intro\nShort intro. " + "x" * 600]
    # Without headers: the whole paper is cut as one text (section names are lines in it).
    assert paper_parts(paper) == ["A Paper Intro Short intro. Results " + "x" * 600]


def test_other_embedding_models_give_vectors_of_the_app_size(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from benchmarks.qasper_retrieval import openai_embeddings

    client = Mock()
    client.embeddings.create.return_value.data = [SimpleNamespace(index=1, embedding=[2.0]), SimpleNamespace(index=0, embedding=[1.0])]
    monkeypatch.setattr("benchmarks.qasper_retrieval.OpenAI", lambda: client)

    assert openai_embeddings("text-embedding-3-large")(["a", "b"]) == [[1.0], [2.0]]
    # Large vectors are shortened to the app's size, so Qdrant would need no change.
    client.embeddings.create.assert_called_once_with(model="text-embedding-3-large", input=["a", "b"], dimensions=EMBEDDING_SIZE)
