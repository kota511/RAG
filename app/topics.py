import os
import re

# Dropped when the cleaned title IS the word.
EXACT_WORDS = ("front matter", "contents", "index", "cover", "bibliography", "references")
# Dropped when the cleaned title is the word or starts with it (whole word).
PREFIX_WORDS = (
    "foreword", "preface", "afterword", "acknowledgements", "acknowledgments", "table of contents",
    "copyright", "about the author", "about the authors", "dedication", "title page", "praise for", "also by",
)


def letters_and_digits(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def is_front_back(title: str, filename: str) -> bool:
    clean = re.sub(r"^[\W\d_]+", "", title.lower()).rstrip()
    clean = re.sub(r"[\W_]+$", "", clean)
    if clean in EXACT_WORDS:
        return True
    if any(clean == word or clean.startswith(word) and not clean[len(word)].isalnum() for word in PREFIX_WORDS):
        return True
    name = letters_and_digits(os.path.splitext(filename)[0])
    return name in (letters_and_digits(title), letters_and_digits(clean))


def study_topics(topics: list[str], filename: str) -> list[str]:
    """The titles worth studying: no front or back matter, no title equal to the file name."""
    kept = [title for title in topics if not is_front_back(title, filename)]
    return kept or list(topics)
