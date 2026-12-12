import io
import re
import textwrap
import uuid
from collections.abc import Collection
from html.parser import HTMLParser

from pypdf import PdfReader

DEFAULT_CHUNK_SIZE = 1000
# About 15% of a chunk is repeated at the start of the next one, so an idea cut
# at a chunk border is still whole in one of the two chunks.
CHUNK_OVERLAP = 150
# One source at most (SPEC 28.8): bigger ones are refused before any paid call.
MAX_TEXT_CHARS = 3_000_000
MAX_PDF_PAGES = 2_000
TEXT_TOO_LONG = f"This source has more than {MAX_TEXT_CHARS:,} characters of text. Split it into smaller parts."
TOO_MANY_PAGES = f"This PDF has more than {MAX_PDF_PAGES:,} pages. Split it into smaller files."


class SourceTooLarge(ValueError):
    """A source over MAX_TEXT_CHARS or MAX_PDF_PAGES; the message says which."""


def extract_text_from_bytes(contents: bytes) -> str:
    return contents.decode("utf-8")


def extract_pdf_pages(contents: bytes) -> list[str]:
    """The text of each page. Stops reading as soon as a limit is passed (SourceTooLarge)."""
    reader = PdfReader(io.BytesIO(contents))
    if len(reader.pages) > MAX_PDF_PAGES:
        raise SourceTooLarge(TOO_MANY_PAGES)
    pages: list[str] = []
    characters = 0
    for page in reader.pages:
        pages.append(page.extract_text() or "")
        # The joined, stripped text is never shorter than its stripped pages together.
        characters += len(pages[-1].strip())
        if characters > MAX_TEXT_CHARS:
            raise SourceTooLarge(TEXT_TOO_LONG)
    return pages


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
    HIDDEN_TAGS = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside", "button", "select", "iframe"}
    HIDDEN_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "menu", "menubar", "dialog", "alertdialog"}
    # Pages often put words like "menu" or "toc" in classes on the whole page, so these are never hidden.
    NEVER_HIDDEN = {"html", "body", "main", "article"}
    # An element whose id or class contains one of these words is clutter.
    CLUTTER_WORDS = {
        "cookie", "cookies", "consent", "gdpr", "sidebar", "breadcrumb", "breadcrumbs", "menu", "dropdown",
        "navbar", "navbox", "navigation", "toc", "footer", "share", "social", "newsletter", "advert",
        "advertisement", "ads", "skip", "jump", "reference", "references", "reflist", "catlinks",
        "editsection", "hatnote", "noprint", "printfooter",
    }
    # Only these start a new line. Text in links, bold and other inline elements stays in its sentence.
    BLOCK_TAGS = {
        "address", "article", "blockquote", "br", "caption", "dd", "div", "dl", "dt", "figcaption", "figure",
        "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "ol", "p", "pre", "section",
        "table", "td", "th", "title", "tr", "ul",
    }
    # Elements with no end tag can never start a hidden part.
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden_tag: str | None = None  # the element that started the hidden part
        self.hidden_depth = 0  # open elements with that tag name inside it

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self.BLOCK_TAGS and not self.hidden_tag:
            self.parts.append("\n")
        if self.hidden_tag:
            if tag == self.hidden_tag:
                self.hidden_depth += 1
        elif tag not in self.VOID_TAGS and self.should_hide(tag, dict(attrs)):
            self.hidden_tag, self.hidden_depth = tag, 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCK_TAGS and not self.hidden_tag:
            self.parts.append("\n")
        if tag == self.hidden_tag:
            self.hidden_depth -= 1
            if not self.hidden_depth:
                self.hidden_tag = None

    def handle_data(self, data: str) -> None:
        # Spaces are kept: "is a <a>system</a> of" must read "is a system of".
        if not self.hidden_tag:
            self.parts.append(data)

    def text(self) -> str:
        """One line per block, with runs of spaces made single and empty lines dropped."""
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        return "\n".join(line for line in lines if line)

    def should_hide(self, tag: str, attrs: dict[str, str | None]) -> bool:
        """True if this element and everything inside it is page clutter, not content.

        `attrs` holds the element's attributes, for example {"id": "p-lang", "class": "vector-menu"}
        (a value can be None). Preview the effect with `python -m app.preview_cleanup <link>`.
        """
        if tag in self.NEVER_HIDDEN:
            return False
        if tag in self.HIDDEN_TAGS or attrs.get("role") in self.HIDDEN_ROLES:
            return True
        if "hidden" in attrs or attrs.get("aria-hidden") == "true":
            return True
        # "mw-jump-link vector-menu" -> {"mw", "jump", "link", "vector", "menu"}
        words = set(re.split(r"[^a-z0-9]+", f"{attrs.get('id') or ''} {attrs.get('class') or ''}".lower()))
        return not words.isdisjoint(self.CLUTTER_WORDS)


def extract_text_from_html(contents: bytes, charset: str | None = None) -> str:
    # No charset, or one Python does not know, falls back to UTF-8.
    try:
        text = contents.decode(charset or "utf-8", errors="replace")
    except (LookupError, ValueError):
        text = contents.decode("utf-8", errors="replace")
    cleaned = visible_text(text, VisibleTextParser())
    # A clutter word on a box around the whole page ("page has-sidebar") would hide
    # the content too. Then keep the basic cleaning, which only drops code and <nav>.
    basic = visible_text(text, BasicTextParser())
    return cleaned if len(cleaned) * 10 >= len(basic) else basic


class BasicTextParser(VisibleTextParser):
    def should_hide(self, tag: str, attrs: dict[str, str | None]) -> bool:
        return tag in {"script", "style", "noscript", "template", "svg", "nav"}


def visible_text(text: str, parser: VisibleTextParser) -> str:
    parser.feed(text)
    parser.close()
    return parser.text()


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = 0,
) -> list[str]:
    """Pack whole sentences into chunks of at most chunk_size characters.

    With overlap > 0, the last sentences of a chunk (at most `overlap`
    characters together) also start the next chunk.
    """
    return [chunk for chunk, _ in chunk_pages([text], chunk_size, overlap)]


def chunk_pages(
    pages: list[str],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = 0,
    breaks: Collection[int] = (),
) -> list[tuple[str, int]]:
    """Chunks of a PDF, each with the page (from 1) where the chunk starts.

    A chunk ends at a page break once it has at least half of chunk_size.
    A shorter one, often the last lines of a page, goes on into the next page,
    so a page break does not leave a tiny chunk. It never goes on into a page
    in `breaks` (where a chapter starts), so a chunk stays in one chapter.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be at least 0 and smaller than chunk_size")

    def joined(parts: list[tuple[str, int]]) -> str:
        return " ".join(part for part, _ in parts)

    chunks: list[list[tuple[str, int]]] = []
    current: list[tuple[str, int]] = []

    for number, page in enumerate(pages, start=1):
        if current and (number in breaks or len(joined(current)) >= chunk_size // 2):
            chunks.append(current)
            current = []
        for part in sentence_parts(page, chunk_size, overlap):
            item = (part, number)
            if current and len(joined(current + [item])) > chunk_size:
                chunks.append(current)
                tail: list[tuple[str, int]] = []
                for previous in reversed(current):
                    # Overlap from an earlier page would make the chunk cite that page.
                    if previous[1] != number or len(joined([previous] + tail)) > overlap:
                        break
                    tail.insert(0, previous)
                # The repeated tail must still leave room for the new part.
                while tail and len(joined(tail + [item])) > chunk_size:
                    tail.pop(0)
                current = tail
            current.append(item)

    if current:
        chunks.append(current)

    return [(joined(chunk), chunk[0][1]) for chunk in chunks]


def sentence_parts(text: str, chunk_size: int, overlap: int) -> list[str]:
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    # Text with no full stops (YouTube captions) is one huge "sentence". Cutting it into
    # overlap-sized parts lets the next chunk repeat the end of the last one, as it does for prose.
    return [
        part
        for sentence in sentences
        for part in textwrap.wrap(
            sentence,
            width=overlap if overlap and len(sentence) > chunk_size else chunk_size,
            break_on_hyphens=False,
        )
    ]


def generate_document_id() -> str:
    return str(uuid.uuid4())


def generate_chunk_id(document_id: str, chunk_index: int) -> str:
    return f"{document_id}:{chunk_index}"


def calculate_lexical_score(query: str, text: str) -> int:
    query_words = set(re.findall(r"\w+", query.casefold()))
    text_words = set(re.findall(r"\w+", text.casefold()))

    return len(query_words & text_words)
