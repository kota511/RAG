"""Shows what the app keeps from a source: the cleaned text, what was removed, and the chunks.

Uses the same fetch checks, cleaner and splitter as the app. No AI calls (a YouTube
link uses one Supadata transcript credit).

    uv run --env-file .env python -m app.preview_cleanup https://en.wikipedia.org/wiki/Photosynthesis
    uv run python -m app.preview_cleanup notes.pdf

The full report goes to data/previews/<name>.txt; a summary is printed.
"""
import re
import sys
from email.message import Message
from pathlib import Path

from app.documents import (
    CHUNK_OVERLAP,
    VisibleTextParser,
    chunk_pages,
    chunk_text,
    extract_pdf_outline,
    extract_pdf_pages,
    extract_text_from_html,
)
from app.sources import YOUTUBE_HOSTS, fetch_page, fetch_youtube_transcript

REPORT_DIR = Path("data/previews")


def all_html_text(contents: bytes, charset: str | None) -> str:
    """Every text line in the page, before the cleaner hides anything."""
    parser = VisibleTextParser()
    parser.should_hide = lambda tag, attrs: False
    try:
        text = contents.decode(charset or "utf-8", errors="replace")
    except (LookupError, ValueError):  # an unknown charset falls back to UTF-8, as in the app
        text = contents.decode("utf-8", errors="replace")
    parser.feed(text)
    parser.close()
    return parser.text()


def load(source: str) -> tuple[str, list[tuple[str, int | None]], str, int]:
    """Returns (cleaned text, chunks with their start page, removed text, raw size in bytes)."""
    if re.match(r"https?://", source):
        host = re.sub(r"^https?://([^/:]+).*$", r"\1", source).lower()
        if host in YOUTUBE_HOSTS:
            text = fetch_youtube_transcript(source)
            return text, text_chunks(text), "", len(text.encode())
        contents, content_type = fetch_page(source)
    else:
        contents = Path(source).read_bytes()
        content_type = {".pdf": "application/pdf", ".html": "text/html", ".htm": "text/html"}.get(
            Path(source).suffix.lower(), "text/plain"
        )
    header = Message()
    header["content-type"] = content_type
    media_type = content_type.split(";")[0].strip().lower()
    if media_type == "application/pdf":
        pages = extract_pdf_pages(contents)
        try:
            outline = extract_pdf_outline(contents)
        except Exception:  # as in the app: a broken bookmark list only means no outline
            outline = []
        # The same split as an upload: a chunk stays inside one chapter.
        chunks = chunk_pages(pages, overlap=CHUNK_OVERLAP, breaks={start for _, start in outline})
        return "\n".join(pages).strip(), chunks, "", len(contents)
    if media_type in ("", "text/html"):
        charset = header.get_content_charset()
        cleaned = extract_text_from_html(contents, charset)
        kept = set(cleaned.splitlines())
        removed = [line for line in all_html_text(contents, charset).splitlines() if line not in kept]
        return cleaned, text_chunks(cleaned), "\n".join(removed), len(contents)
    text = contents.decode("utf-8", errors="replace")
    return text, text_chunks(text), "", len(contents)


def text_chunks(text: str) -> list[tuple[str, None]]:
    return [(chunk, None) for chunk in chunk_text(text, overlap=CHUNK_OVERLAP)]


def report(source: str) -> Path:
    text, chunks, removed, raw_bytes = load(source)

    lines = [
        f"Source: {source}",
        f"Raw size: {raw_bytes:,} bytes",
        f"Kept text: {len(text):,} characters, {len(text.splitlines()):,} lines",
        f"Removed text: {len(removed):,} characters, {len(removed.splitlines()):,} lines",
        f"Chunks: {len(chunks)} (at most 1,000 characters, {CHUNK_OVERLAP} characters overlap)",
        "",
        "=" * 30 + " KEPT TEXT " + "=" * 30,
        text,
        "",
        "=" * 30 + " REMOVED TEXT (HTML only) " + "=" * 30,
        removed or "(nothing)",
        "",
        "=" * 30 + " CHUNKS " + "=" * 30,
    ]
    for index, (chunk, page) in enumerate(chunks):
        where = f", page {page}" if page else ""
        lines += [f"--- chunk {index}{where}, {len(chunk)} characters ---", chunk, ""]

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9]+", "_", source.split("://")[-1]).strip("_")[:80] or "source"
    path = REPORT_DIR / f"{name}.txt"
    path.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:5]))
    print(f"Full report: {path}")
    return path


if __name__ == "__main__":
    report(sys.argv[1])
