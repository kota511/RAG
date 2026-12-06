import os
import re

# A title is dropped when it is, or starts with (whole word), one of these.
FRONT_BACK_WORDS = (
    "foreword", "preface", "afterword", "acknowledgements", "acknowledgments", "contents",
    "table of contents", "index", "copyright", "about the author", "about the authors",
    "dedication", "title page", "cover", "bibliography", "references", "praise for", "also by",
)


def letters_and_digits(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def is_front_back(title: str, filename: str) -> bool:
    clean = re.sub(r"^[\W\d_]+", "", title.lower()).rstrip()
    if clean.rstrip(" .:;,-)") == "front matter":
        return True
    if any(clean == word or clean.startswith(word) and not clean[len(word)].isalnum() for word in FRONT_BACK_WORDS):
        return True
    return letters_and_digits(title) == letters_and_digits(os.path.splitext(filename)[0])


def study_topics(topics: list[str], filename: str) -> list[str]:
    """The titles worth studying: no front or back matter, no title equal to the file name."""
    kept = [title for title in topics if not is_front_back(title, filename)]
    return kept or list(topics)
