import io
import re
import textwrap
import uuid
from html.parser import HTMLParser

from pypdf import PdfReader

DEFAULT_CHUNK_SIZE = 1000
# About 15% of a chunk is repeated at the start of the next one, so an idea cut
# at a chunk border is still whole in one of the two chunks.
CHUNK_OVERLAP = 150


def extract_text_from_bytes(contents: bytes) -> str:
    return contents.decode("utf-8")


def extract_pdf_pages(contents: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(contents))
    return [page.extract_text() or "" for page in reader.pages]


def extract_text_from_pdf(contents: bytes) -> str:
    return "\n".join(extract_pdf_pages(contents)).strip()


def extract_pdf_outline(contents: bytes) -> list[tuple[str, int]]:
    """Chapter titles and their first page (1-based) from the PDF's bookmarks."""
    reader = PdfReader(io.BytesIO(contents))

    def entries(items: list) -> list[tuple[str, int]]:
        found = []
        for item in items:
            if isinstance(item, list):
                continue  # children of the entry before; only one level is used
            page = reader.get_destination_page_number(item)
            if item.title and item.title.strip() and page is not None and page >= 0:
                found.append((item.title.strip(), page + 1))
        return found

    outline = reader.outline
    top = entries(outline)
    if len(top) == 1:
        # One entry (often the book title) wrapping everything: use its children.
        children = next((item for item in outline if isinstance(item, list)), [])
        top = entries(children) or top
    return sorted(top, key=lambda entry: entry[1])


class VisibleTextParser(HTMLParser):
    HIDDEN_TAGS = {"script", "style", "noscript", "template", "svg", "nav"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self.HIDDEN_TAGS:
            self.hidden_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self.HIDDEN_TAGS and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth and data.strip():
            self.parts.append(" ".join(data.split()))


def extract_text_from_html(contents: bytes, charset: str | None = None) -> str:
    # No charset, or one Python does not know, falls back to UTF-8.
    try:
        text = contents.decode(charset or "utf-8", errors="replace")
    except (LookupError, ValueError):
        text = contents.decode("utf-8", errors="replace")
    parser = VisibleTextParser()
    parser.feed(text)
    parser.close()
    return "\n".join(parser.parts)


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = 0,
) -> list[str]:
    """Pack whole sentences into chunks of at most chunk_size characters.

    With overlap > 0, the last sentences of a chunk (at most `overlap`
    characters together) also start the next chunk.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be at least 0 and smaller than chunk_size")

    sentences = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    parts = [
        part
        for sentence in sentences
        for part in textwrap.wrap(sentence, width=chunk_size, break_on_hyphens=False)
    ]
    chunks: list[str] = []
    current: list[str] = []

    for part in parts:
        if current and len(" ".join(current + [part])) > chunk_size:
            chunks.append(" ".join(current))
            tail: list[str] = []
            for previous in reversed(current):
                if len(" ".join([previous] + tail)) > overlap:
                    break
                tail.insert(0, previous)
            # The repeated tail must still leave room for the new part.
            while tail and len(" ".join(tail + [part])) > chunk_size:
                tail.pop(0)
            current = tail
        current.append(part)

    if current:
        chunks.append(" ".join(current))

    return chunks


def generate_document_id() -> str:
    return str(uuid.uuid4())


def generate_chunk_id(document_id: str, chunk_index: int) -> str:
    return f"{document_id}:{chunk_index}"


def calculate_lexical_score(query: str, text: str) -> int:
    query_words = set(re.findall(r"\w+", query.casefold()))
    text_words = set(re.findall(r"\w+", text.casefold()))

    return len(query_words & text_words)
