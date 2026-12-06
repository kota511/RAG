"""24.58: the hand-mark file survives a spreadsheet program (';' cells, short rows, byte order mark)."""
import json
import sys
from pathlib import Path

import pytest

from benchmarks import answer_quality
from benchmarks.answer_quality import agreement, write_label_file

BOM = b"\xef\xbb\xbf"
HEADER_COMMA = "question_id,question,gold_answers,answer,human_correct"
HEADER_SEMI = "question_id;question;gold_answers;answer;human_correct"


def read_labels(path: Path) -> dict[str, str]:
    return answer_quality.read_labels(path)  # looked up per call, so each test fails by itself


def judged(*pairs: tuple[str, bool]) -> list[dict]:
    return [{"question_id": q, "question": f"Q {q}?", "gold_answers": ["g"], "answer": "a",
             "answerable": True, "refused": False, "judge_correct": v} for q, v in pairs]


def put(tmp_path: Path, content: bytes) -> Path:
    path = tmp_path / "labels.csv"
    path.write_bytes(content)
    return path


# ---- reading

def test_a_file_from_write_label_file_reads_with_blank_marks(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    assert write_label_file(judged(("a1", True), ("b2", False), ("c3", True)), path) is True
    assert read_labels(path) == {"a1": "", "b2": "", "c3": ""}


@pytest.mark.parametrize("content,expected", [
    (f"{HEADER_SEMI}\r\nq1;Q one;g1;ans;1\r\nq2;Q two;g2;ans;0\r\n", {"q1": "1", "q2": "0"}),
    (f"{HEADER_SEMI}\nx9;Why;g | h;ans;0\nx8;What;g;ans;\n", {"x9": "0", "x8": ""}),
    (f'{HEADER_SEMI}\r\nq1;"Hello, world?";g;"a, b";1\r\nq2;Plain;g;a;0\r\n', {"q1": "1", "q2": "0"}),
])
def test_a_semicolon_file_gives_the_marks(tmp_path: Path, content: str, expected: dict) -> None:
    assert read_labels(put(tmp_path, content.encode("utf-8"))) == expected


def test_a_comma_file_gives_the_marks(tmp_path: Path) -> None:
    content = f'{HEADER_COMMA}\r\nq1,"Is it, or not?",g,a,1\r\nq2,Q,g,a,0\r\n'
    assert read_labels(put(tmp_path, content.encode("utf-8"))) == {"q1": "1", "q2": "0"}


@pytest.mark.parametrize("header,sep", [(HEADER_COMMA, ","), (HEADER_SEMI, ";")])
def test_a_byte_order_mark_is_accepted(tmp_path: Path, header: str, sep: str) -> None:
    rows = [["q1", "Q", "g", "a", "1"], ["q2", "Q", "g", "a", "0"]]
    text = header + "\r\n" + "\r\n".join(sep.join(r) for r in rows) + "\r\n"
    assert read_labels(put(tmp_path, BOM + text.encode("utf-8"))) == {"q1": "1", "q2": "0"}


@pytest.mark.parametrize("content", [
    f"{HEADER_COMMA}\r\nq1,Q,g,a\r\nq2,Q,g,a,1\r\n",
    f"{HEADER_SEMI}\r\nq1;Q;g;a\r\nq2;Q;g;a;1\r\n",
    f"{HEADER_COMMA}\r\nq1\r\nq2,Q,g,a,1\r\n",
])
def test_a_short_row_gives_a_blank_mark_and_works_with_agreement(tmp_path: Path, content: str) -> None:
    labels = read_labels(put(tmp_path, content.encode("utf-8")))
    assert labels == {"q1": "", "q2": "1"}
    got = agreement(judged(("q1", True), ("q2", True)), labels)
    assert (got["n"], got["agree"]) == (1, 1)


@pytest.mark.parametrize("header", [
    "id,question,gold_answers,answer,human_correct",
    "question_id,question,gold_answers,answer,mark",
    "id;question;gold_answers;answer;human_correct",
    "question_id;question;gold_answers;answer;verdict",
])
def test_a_file_without_the_needed_columns_raises_and_names_the_file(tmp_path: Path, header: str) -> None:
    path = tmp_path / "my_marks.csv"
    sep = ";" if ";" in header else ","
    path.write_bytes((header + "\r\n" + sep.join(["q1", "Q", "g", "a", "1"]) + "\r\n").encode("utf-8"))
    with pytest.raises(ValueError, match="my_marks.csv"):
        read_labels(path)


# ---- do not overwrite

@pytest.mark.parametrize("content", [
    f"{HEADER_SEMI}\r\nq1;Q;g;a;1\r\nq2;Q;g;a;\r\n",
    f"{HEADER_SEMI}\r\nq1;Q;g;a;\r\nq2;Q;g;a;0\r\n",
    f"{HEADER_COMMA}\r\nq1,Q,g,a\r\nq2,Q,g,a,1\r\n",
    f"{HEADER_COMMA}\r\nq1,Q,g,a, 1 \r\nq2,Q,g,a,\r\n",
    f"{HEADER_SEMI}\r\nq1;Q;g;a; 0 \r\n",
])
def test_a_file_with_a_mark_is_left_alone(tmp_path: Path, content: str) -> None:
    for prefix in (b"", BOM):
        path = put(tmp_path, prefix + content.encode("utf-8"))
        before = path.read_bytes()
        assert write_label_file(judged(("n1", True), ("n2", False)), path) is False
        assert path.read_bytes() == before


@pytest.mark.parametrize("content", [
    b"question_id,question,gold_answers,answer,mark\r\nq1,Q,g,a,1\r\n",
    b"id;question;gold_answers;answer;human_correct\r\nq1;Q;g;a;1\r\n",
    b"just some text\r\n",
])
def test_a_file_that_cannot_be_read_is_left_alone(tmp_path: Path, content: bytes) -> None:
    path = put(tmp_path, content)
    assert write_label_file(judged(("n1", True)), path) is False
    assert path.read_bytes() == content


@pytest.mark.parametrize("content", [
    f"{HEADER_COMMA}\r\nq1,Q,g,a,\r\nq2,Q,g,a,\r\n",
    f"{HEADER_SEMI}\r\nq1;Q;g;a;\r\nq2;Q;g;a;\r\n",
    f"{HEADER_COMMA}\r\nq1,Q,g,a\r\nq2,Q\r\n",  # short rows, no mark: must not raise
    f"{HEADER_SEMI}\r\nq1;Q;g;a;   \r\n",
])
def test_a_file_with_no_mark_is_written_over(tmp_path: Path, content: str) -> None:
    path = put(tmp_path, content.encode("utf-8"))
    assert write_label_file(judged(("n1", True), ("n2", False)), path) is True
    assert read_labels(path) == {"n1": "", "n2": ""}


def test_a_missing_file_is_written(tmp_path: Path) -> None:
    path = tmp_path / "new.csv"
    assert write_label_file(judged(("n1", True)), path) is True
    assert read_labels(path) == {"n1": ""}


# ---- --labels

def test_the_labels_option_reads_a_semicolon_file_with_a_byte_order_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = judged(("q1", True), ("q2", False), ("q3", True))
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"rows": rows}), encoding="utf-8")
    labels = tmp_path / "labels.csv"
    text = f"{HEADER_SEMI}\r\nq1;Q;g;a;1\r\nq2;Q;g;a;1\r\nq3;Q;g;a\r\n"
    labels.write_bytes(BOM + text.encode("utf-8"))
    monkeypatch.setattr(sys, "argv", ["answer_quality", "--output", str(report), "--labels", str(labels)])
    answer_quality.main()
    saved = json.loads(report.read_text(encoding="utf-8"))["judge_agreement"]
    assert (saved["n"], saved["agree"]) == (2, 1)  # q3 blank; q1 agrees; q2 disagrees
