import io
import re
import textwrap
import uuid

from pypdf import PdfReader

DEFAULT_CHUNK_SIZE = 1000


def extract_text_from_bytes(contents: bytes) -> str:
    return contents.decode("utf-8")


def extract_text_from_pdf(contents: bytes) -> str:
    reader = PdfReader(io.BytesIO(contents))
    return "\n".join(page.extract_text() for page in reader.pages).strip()


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> list[str]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")

    sentences = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        for part in textwrap.wrap(
            sentence,
            width=chunk_size,
            break_on_hyphens=False,
        ):
            candidate = f"{current} {part}".strip()
            if current and len(candidate) > chunk_size:
                chunks.append(current)
                current = part
            else:
                current = candidate

    if current:
        chunks.append(current)

    return chunks


def generate_document_id() -> str:
    return str(uuid.uuid4())


def generate_chunk_id(document_id: str, chunk_index: int) -> str:
    return f"{document_id}:{chunk_index}"


def calculate_lexical_score(query: str, text: str) -> int:
    query_words = set(re.findall(r"\w+", query.casefold()))
    text_words = set(re.findall(r"\w+", text.casefold()))

    return len(query_words & text_words)
