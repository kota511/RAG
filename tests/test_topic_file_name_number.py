"""SPEC 24.19: the file name match ignores leading numbers and punctuation in the title."""

import pytest

from app.topics import study_topics


@pytest.mark.parametrize("title", ["1 Biology", "1. Biology", "2) biology", "Biology."])
def test_a_numbered_title_equal_to_the_file_name_is_dropped(title: str) -> None:
    assert study_topics([title, "Cells"], "Biology.pdf") == ["Cells"]


def test_a_file_name_that_starts_with_a_number_still_matches_the_whole_title() -> None:
    assert study_topics(["2024 Report", "Sales"], "2024 Report.pdf") == ["Sales"]


def test_a_numbered_title_that_differs_from_the_file_name_stays() -> None:
    assert study_topics(["1 Biology basics", "Cells"], "Biology.pdf") == ["1 Biology basics", "Cells"]
