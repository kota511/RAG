import os
import threading
import uuid
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from email.message import Message
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import openai
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from qdrant_client import models
from starlette.middleware.sessions import SessionMiddleware
from starlette.routing import Route

from app.auth import router as auth_router, session_user_id
from app.answers import AnswerSource, generate_answer, rewrite_question
from app.documents import (
    CHUNK_OVERLAP,
    MAX_TEXT_CHARS,
    TEXT_TOO_LONG,
    SourceTooLarge,
    calculate_lexical_score,
    chunk_pages,
    chunk_text,
    extract_pdf_outline,
    extract_pdf_pages,
    extract_text_from_bytes,
    extract_text_from_html,
    generate_chunk_id,
    generate_document_id,
)
from app import learning, mcp_auth
from app.embeddings import create_embeddings
from app.hybrid import document_vector, fuse_with_rerank, query_vector, reciprocal_rank_fusion
from app.topics import study_topics
from app.quiz import GradeResult, QuizDepth, generate_quiz, generate_topics, grade_answer
from app.rerank import RERANK_CANDIDATES, rerank_scores
from app.sources import fetch_page, fetch_youtube_transcript
from app.vector_store import (
    COLLECTION_NAME,
    KEYWORD_COLLECTION,
    create_qdrant_client,
    ensure_collection,
    generate_point_id,
)

qdrant_client = create_qdrant_client()

INSUFFICIENT_CONTEXT_ANSWER = (
    "I don't have enough information in the uploaded documents to answer that question."
)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
EMBEDDING_BATCH_SIZE = 100
QUIZ_MAX_CHUNKS = 20
# The React page, built by `npm run build` in frontend/ (the Docker build does it too).
BUILT_PAGE_DIR = Path(__file__).parent / "static" / "dist"
INDEX_PAGE = BUILT_PAGE_DIR / "index.html"
# Fewer chunks than this get one topic without asking the model.
TOPIC_MIN_CHUNKS = 4
TOPIC_SAMPLE_CHUNKS = 150
WHOLE_SOURCE = "Whole source"
FRONT_MATTER = "Front matter"
# Hybrid search: each search fetches this many candidates per wanted result.
CANDIDATES_PER_RESULT = 4
# Follow-up questions are rewritten with this many earlier chat messages.
HISTORY_MESSAGES = 3
MAX_QUOTE_CHARS = 400
# A saved quiz key point is cut to this, so grading (which allows this much) accepts it.
MAX_KEY_POINT_CHARS = 300
# Typed input per AI request (about one page). Stops huge pastes that cost money;
# the AI's answers have no length cap.
MAX_INPUT_CHARS = 4000
# Per user: AI requests (uploads, answers, quizzes, grades) per UTC day, and sources kept.
DAILY_AI_LIMIT = 150
MAX_SOURCES_PER_USER = 25
SESSION_DAYS = 14
STATIC_DIR = Path(__file__).parent / "static"
# Served by the MCP app (SPEC 26): OAuth discovery and endpoints, and /mcp with its own bearer check.
MCP_PATHS = (
    "/mcp", "/authorize", "/token", "/register", "/revoke", "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp",
)
# OAuth endpoints that use no cookie: open to any site (CORS *), so no cross-site check (SPEC 26.31).
NO_COOKIE_PATHS = {"/register", "/token", "/revoke"}
# Open without signing in: the page shows its own sign-in screen.
OPEN_PATHS = {
    "/", "/health", "/auth/login", "/auth/callback", "/privacy", "/terms",
    "/favicon.ico", "/apple-touch-icon.png", *MCP_PATHS,
}
REQUIRED_SETTINGS = ("SESSION_SECRET", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    missing = [name for name in REQUIRED_SETTINGS if not os.getenv(name)]
    if missing:
        raise RuntimeError(f"{', '.join(missing)} must be set")
    app.state.db_path = os.getenv("STUDY_DB_PATH", "data/study.db")
    learning.init_db(app.state.db_path)
    app.state.public_url = public_url()
    mcp_server, app.state.mcp_app = mcp_tools.build(app.state.db_path, app.state.public_url)
    try:
        ensure_collection(qdrant_client)
        add_missing_keyword_vectors()
        async with mcp_server.session_manager.run():
            yield
    finally:
        qdrant_client.close()


def public_url() -> str:
    """The site's address (SPEC 26.1): the OAuth issuer; the MCP resource is this + "/mcp"."""
    return os.getenv("PUBLIC_URL") or "https://" + (os.getenv("SITE_ADDRESS") or "localhost")


def add_missing_keyword_vectors() -> None:
    """Chunks stored before hybrid search get keyword vectors (from their text, no paid calls)."""
    if qdrant_client.count(KEYWORD_COLLECTION, exact=True).count >= qdrant_client.count(
        COLLECTION_NAME, exact=True
    ).count:
        return
    offset = None
    while True:
        points, offset = qdrant_client.scroll(
            collection_name=COLLECTION_NAME, limit=256, offset=offset,
            with_payload=["document_id", "chunk_id", "text", "user_id", "header"], with_vectors=False,
        )
        # The same text as an upload: "file name – chapter" and the part (SPEC 28.14).
        keyword_points = [
            models.PointStruct(
                id=point.id,
                vector={"bm25": document_vector(search_text(point.payload.get("header", ""), point.payload["text"]))},
                payload={
                    "document_id": point.payload["document_id"],
                    "chunk_id": point.payload["chunk_id"],
                    **({"user_id": point.payload["user_id"]} if "user_id" in point.payload else {}),
                },
            )
            for point in points
            if {"document_id", "chunk_id", "text"} <= point.payload.keys()
        ]
        if keyword_points:
            qdrant_client.upsert(collection_name=KEYWORD_COLLECTION, points=keyword_points, wait=True)
        if offset is None:
            return


app = FastAPI(title="RAG API", lifespan=lifespan)


@app.exception_handler(openai.OpenAIError)
async def openai_error(request: Request, error: openai.OpenAIError) -> JSONResponse:
    return JSONResponse({"detail": "The AI service failed. Try again later."}, status_code=502)


@app.middleware("http")
async def require_user(request: Request, call_next):
    # A middleware also covers /docs, /redoc and /openapi.json, and runs before validation.
    if request.url.path not in OPEN_PATHS and not request.url.path.startswith("/assets/"):
        user_id = session_user_id(request)
        if user_id is None and request.url.path == "/oauth/consent" and request.method == "GET":
            # Back to this consent page after the Google sign-in (auth_callback reads it).
            if request.url.query:
                request.session["after_sign_in"] = f"/oauth/consent?{request.url.query}"
            return RedirectResponse("/auth/login", status_code=303)
        if user_id is None:
            return JSONResponse({"detail": "Not signed in"}, status_code=401)
        request.state.user_id = user_id
        # An upload compares this before it saves: the account may be deleted while it runs.
        request.state.account_deletions = account_deletions.get(user_id, 0)
    # Cross-site check: a browser sends Origin on these methods; it must name this host and port.
    # "Origin: null" has no host, so it is refused too.
    origin = request.headers.get("origin")
    if (request.method in ("POST", "PUT", "PATCH", "DELETE") and origin is not None
            and request.url.path not in NO_COOKIE_PATHS):
        origin_host = urlsplit(origin).netloc.lower()
        if not origin_host or origin_host != request.headers.get("host", "").lower():
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


# Added after require_user, so it runs first and the session is ready for it.
# Signed cookie (itsdangerous), HttpOnly, HTTPS only, not sent on cross-site POSTs.
app.add_middleware(
    SessionMiddleware, secret_key=os.getenv("SESSION_SECRET", ""),
    max_age=SESSION_DAYS * 24 * 3600, same_site="lax", https_only=True,
)
app.include_router(auth_router)
app.include_router(mcp_auth.router)


def user_id_of(request: Request) -> str:
    return request.state.user_id


def daily_limit_reached() -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=f"Daily limit reached ({DAILY_AI_LIMIT} AI requests). Try again tomorrow (UTC).",
    )


def use_ai(request: Request) -> None:
    """Counts one AI request; refuses it when the user's daily limit is used up."""
    if not learning.use_ai_request(request.app.state.db_path, user_id_of(request), DAILY_AI_LIMIT):
        raise daily_limit_reached()


# One lock per user (one server process): saving a source, deleting the account and saving a
# quiz never run at the same time for one user (SPEC 28.5, 28.12, 28.13).
user_locks: dict[str, threading.Lock] = {}
# Account deletions per user ID since the start; an upload that sees a change keeps nothing.
account_deletions: dict[str, int] = {}


def user_lock(user_id: str) -> threading.Lock:
    return user_locks.setdefault(user_id, threading.Lock())


def check_source_cap(user_id: str) -> None:
    if len(scroll_payloads(document_filter(user_id, first_chunk=True), ID_FIELDS)) >= MAX_SOURCES_PER_USER:
        raise HTTPException(
            status_code=400,
            detail=f"You have {MAX_SOURCES_PER_USER} sources. Delete one to add another.",
        )


def check_can_add(request: Request) -> None:
    """Refuses a new source before any download, paid call or PDF reading; counts nothing (SPEC 28.4)."""
    check_source_cap(user_id_of(request))
    if learning.ai_requests_today(request.app.state.db_path, user_id_of(request)) >= DAILY_AI_LIMIT:
        raise daily_limit_reached()


class AccountResponse(BaseModel):
    email: str
    name: str | None = None
    picture: str | None = None
    member_since: str
    ai_requests_today: int
    daily_ai_limit: int
    sources: int
    max_sources: int


class DocumentChunk(BaseModel):
    chunk_index: int
    text: str
    chunk_id: str


class DocumentUploadResponse(BaseModel):
    filename: str | None
    content_type: str | None
    size_bytes: int
    text: str
    character_count: int
    chunk_count: int
    chunks: list[DocumentChunk]
    document_id: str


class DocumentDetail(DocumentUploadResponse):
    topics: list[str]
    module_id: str | None = None


ModuleName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class ModuleCreate(BaseModel):
    name: ModuleName
    exam_date: date | None = None


class ModuleUpdate(BaseModel):
    name: ModuleName | None = None
    exam_date: date | None = None


class DocumentModule(BaseModel):
    module_id: str | None


class LinkRequest(BaseModel):
    url: str = Field(min_length=1)


class SearchResult(BaseModel):
    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    score: float
    page: int | None = None
    # "file name – chapter" of a PDF part: searched with the text, never sent to the page.
    header: str = Field(default="", exclude=True)


class DocumentSummary(BaseModel):
    document_id: str
    filename: str | None
    content_type: str | None
    size_bytes: int
    character_count: int
    chunk_count: int
    topics: list[str] = []
    has_file: bool = False
    module_id: str | None = None


class ChunkDetail(BaseModel):
    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    page: int | None = None
    topic: str | None = None


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)
    limit: int = Field(default=5, ge=1, le=20)
    # The page sends true so a follow-up ("explain that simply") is rewritten
    # with the last chat messages before the search.
    use_chat_history: bool = False
    # Searches only the sources of this module.
    module_id: str | None = None


class AnswerResponse(BaseModel):
    answer: str
    insufficient_context: bool
    citations: list[SearchResult]


class ChatMessage(AnswerResponse):
    question: str
    asked_at: str


class QuizRequest(BaseModel):
    # null: one question per part the quiz uses (at most QUIZ_MAX_CHUNKS).
    count: int | None = Field(ge=1, le=30)
    # spread: the whole source, spread evenly. new: parts never quizzed.
    # weak: parts whose latest answer was not correct. deep: the next parts
    # never quizzed, in reading order. topic: one topic (needs `topic`).
    mode: Literal["spread", "new", "weak", "deep", "topic"] = "spread"
    topic: str | None = None
    depth: QuizDepth = "mixed"


class SourcesQuizRequest(QuizRequest):
    document_ids: list[str] = Field(min_length=1, max_length=QUIZ_MAX_CHUNKS)


class QuizItem(BaseModel):
    question: str
    chunk_id: str
    document_id: str
    quote: str | None = None
    key_points: list[str] = []
    page: int | None = None
    topic: str | None = None


class QuizResponse(BaseModel):
    quiz_id: str
    questions: list[QuizItem]


class GradeRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)
    chunk_id: str
    answer: str = Field(pattern=r"\S", max_length=MAX_INPUT_CHARS)  # at least one character that is not a space
    # The page sends back the key points the quiz gave, so the grader knows what a full answer has.
    key_points: list[Annotated[str, Field(max_length=MAX_KEY_POINT_CHARS)]] = Field(default=[], max_length=5)
    quote: str | None = Field(default=None, max_length=1000)
    quiz_id: str | None = Field(default=None, max_length=100)
    # 1 guess, 2 fairly sure, 3 sure. Strict: "2" and 2.5 are refused.
    confidence: Annotated[int, Field(strict=True, ge=1, le=3)] | None = None


class ReviewItem(BaseModel):
    question: str
    chunk_id: str
    document_id: str
    score: int
    answer: str
    feedback: str
    attempted_at: str
    attempt_count: int
    missing_points: list[str] = []
    quote: str | None = None
    key_points: list[str] = []
    confidence: int | None = None


class DueItem(ReviewItem):
    ease: float
    due_at: datetime


class DueResponse(BaseModel):
    items: list[DueItem]
    due_count: int
    next_due_at: datetime | None


class TopicProgress(BaseModel):
    title: str
    chunk_count: int
    covered_chunks: int
    mastery: float


class ProgressItem(BaseModel):
    document_id: str
    filename: str | None
    attempt_count: int
    average_score: float
    latest_attempt_at: str
    # Coverage: parts of the source with at least one answered question.
    # Mastery: the latest score of every part, unanswered parts count as 0,
    # as a share of the best possible (0 to 1).
    chunk_count: int = 0
    covered_chunks: int = 0
    coverage: float = 0.0
    mastery: float = 0.0
    questions_mastered: int = 0
    questions_to_review: int = 0
    weak_parts: int = 0
    topics: list[TopicProgress] = []


@app.get("/", include_in_schema=False)
def index_page() -> FileResponse:
    # no-cache: the browser checks for a new page after each deploy (cheap with the ETag).
    return FileResponse(INDEX_PAGE, headers={"Cache-Control": "no-cache"})


# The page's code and styles, fonts and the PDF viewer, served from here so visitors'
# browsers do not contact other sites. check_dir=False: the server starts before a build.
app.mount("/assets", StaticFiles(directory=BUILT_PAGE_DIR / "assets", check_dir=False), name="assets")


# Browsers, bookmarks and connector lists ask for these fixed addresses (Vite copies them from public/).
@app.get("/favicon.ico", include_in_schema=False)
@app.get("/apple-touch-icon.png", include_in_schema=False)
def site_icon(request: Request) -> FileResponse:
    return FileResponse(BUILT_PAGE_DIR / request.url.path.lstrip("/"), headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/privacy", include_in_schema=False)
def privacy_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "privacy.html", headers={"Cache-Control": "no-cache"})


@app.get("/terms", include_in_schema=False)
def terms_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "terms.html", headers={"Cache-Control": "no-cache"})


@app.get("/account")
def get_account(request: Request) -> AccountResponse:
    user = learning.get_user(request.app.state.db_path, user_id_of(request))
    if user is None:
        raise HTTPException(status_code=404, detail="Account not found")
    user_id = user["id"]
    return AccountResponse(
        email=user["email"],
        name=user["name"],
        picture=user["picture"],
        member_since=user["created_at"],
        ai_requests_today=learning.ai_requests_today(request.app.state.db_path, user_id),
        daily_ai_limit=DAILY_AI_LIMIT,
        sources=len(scroll_payloads(document_filter(user_id, first_chunk=True), ID_FIELDS)),
        max_sources=MAX_SOURCES_PER_USER,
    )


@app.delete("/account", status_code=204)
def delete_account(request: Request) -> Response:
    """Deletes the user and everything they saved: sources, files, answers, chat."""
    user_id = user_id_of(request)
    with user_lock(user_id):
        account_deletions[user_id] = account_deletions.get(user_id, 0) + 1
        for payload in scroll_payloads(document_filter(user_id, first_chunk=True), ID_FIELDS):
            pdf_path(payload["document_id"]).unlink(missing_ok=True)
        for collection in (COLLECTION_NAME, KEYWORD_COLLECTION):
            qdrant_client.delete(
                collection_name=collection, points_selector=document_filter(user_id), wait=True
            )
        learning.delete_user(request.app.state.db_path, user_id)
    request.session.clear()
    return Response(status_code=204)


@app.get("/account/mcp-clients")
def list_mcp_clients(request: Request) -> list[dict]:
    """The MCP apps (Claude and others) that hold a live token of this user."""
    return mcp_auth.connected_clients(request.app.state.db_path, user_id_of(request))


@app.delete("/account/mcp-clients/{client_id}", status_code=204)
def disconnect_mcp_client(client_id: str, request: Request) -> Response:
    if not mcp_auth.disconnect(request.app.state.db_path, user_id_of(request), client_id):
        raise HTTPException(status_code=404, detail="App not found")
    return Response(status_code=204)


def read_pdf(contents: bytes) -> list[str]:
    """The text of each page."""
    try:
        pages = extract_pdf_pages(contents)
    except SourceTooLarge as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:  # pypdf raises many error types, not only PyPdfError
        raise HTTPException(status_code=400, detail="File is not a readable PDF") from error
    if not "\n".join(pages).strip():
        raise HTTPException(
            status_code=400,
            detail="PDF has no text (scanned pages are not supported). Upload a text file instead.",
        )
    return pages


def read_outline(contents: bytes) -> list[tuple[str, int]]:
    try:
        return extract_pdf_outline(contents)
    except Exception:  # a broken bookmark list only means: no outline
        return []


def read_text(contents: bytes) -> str:
    try:
        text = extract_text_from_bytes(contents)
    except UnicodeDecodeError as error:
        raise HTTPException(status_code=400, detail="File must be valid UTF-8") from error
    if not text.strip():
        raise HTTPException(status_code=400, detail="File is empty")
    return text


@app.post("/documents")
def upload_document(request: Request, file: UploadFile = File(...)) -> DocumentUploadResponse:
    if file.content_type not in ("text/plain", "application/pdf"):
        raise HTTPException(status_code=415, detail="Unsupported file type")

    if file.size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is too large")

    check_can_add(request)
    contents = file.file.read()
    if file.content_type == "application/pdf":
        return index_pdf(request, contents, file.filename)
    text = read_text(contents)
    return index_document(request, text, file.filename, file.content_type, len(contents))


def index_pdf(request: Request, contents: bytes, filename: str | None) -> DocumentUploadResponse:
    pages = read_pdf(contents)
    return index_document(
        request, "\n".join(pages).strip(), filename, "application/pdf", len(contents),
        pages=pages, pdf=contents,
    )


@app.post("/documents/url")
def add_web_page(body: LinkRequest, request: Request) -> DocumentUploadResponse:
    check_can_add(request)
    contents, content_type = fetch_page(body.url)
    header = Message()
    header["content-type"] = content_type
    media_type = content_type.split(";")[0].strip().lower()
    if media_type == "application/pdf":
        return index_pdf(request, contents, body.url)
    elif media_type == "text/plain":
        text = read_text(contents)
    elif media_type in ("", "text/html"):
        media_type = "text/html"
        text = extract_text_from_html(contents, header.get_content_charset())
        if not text:
            raise HTTPException(status_code=400, detail="Page has no readable text")
    else:
        raise HTTPException(status_code=415, detail="Unsupported page type")
    return index_document(request, text, body.url, media_type, len(contents))


@app.post("/documents/youtube")
def add_youtube_video(body: LinkRequest, request: Request) -> DocumentUploadResponse:
    check_can_add(request)  # the transcript service is paid too
    text = fetch_youtube_transcript(body.url)
    return index_document(request, text, body.url, "text/plain", len(text.encode()))


def spread_evenly(items: list, count: int) -> list:
    """`count` items spread from the first to the last, always keeping both."""
    n = len(items)
    if n <= count:
        return items
    if count == 1:
        return items[:1]
    return [items[round(i * (n - 1) / (count - 1))] for i in range(count)]


def assign_topics(
    texts: list[str], pages: list[int | None], outline: list[tuple[str, int]]
) -> list[str]:
    """One topic title per chunk: from the PDF's chapters, else named by the model."""
    if outline and pages and pages[0] is not None:
        return [
            next((title for title, start in reversed(outline) if start <= page), FRONT_MATTER)
            for page in pages
        ]
    if len(texts) < TOPIC_MIN_CHUNKS:
        return [WHOLE_SOURCE] * len(texts)
    sample = spread_evenly(list(range(len(texts))), TOPIC_SAMPLE_CHUNKS)
    plan = generate_topics([{"chunk_index": i, "start": texts[i][:200]} for i in sample])
    starts = sorted(
        {topic.first_chunk_index: topic.title.strip() for topic in (plan.topics if plan else [])
         if 0 <= topic.first_chunk_index < len(texts) and topic.title.strip()}.items()
    )
    if not starts:
        return [WHOLE_SOURCE] * len(texts)
    starts[0] = (0, starts[0][1])  # the first topic always starts at the beginning
    return [next(title for start, title in reversed(starts) if start <= i) for i in range(len(texts))]


def files_dir() -> Path:
    # Original PDFs sit next to the study database (the same Docker volume).
    return Path(app.state.db_path).parent / "files"


def pdf_path(document_id: str) -> Path:
    return files_dir() / f"{document_id}.pdf"


def index_document(
    request: Request, text: str, filename: str | None, content_type: str | None, size_bytes: int,
    pages: list[str] | None = None, pdf: bytes | None = None,
) -> DocumentUploadResponse:
    user_id = user_id_of(request)
    if len(text) > MAX_TEXT_CHARS:
        raise HTTPException(status_code=400, detail=TEXT_TOO_LONG)
    use_ai(request)
    document_id = generate_document_id()
    # A PDF chunk knows the page where it starts, and stays inside one chapter.
    outline = read_outline(pdf) if pdf else []
    pieces = (
        chunk_pages(pages, overlap=CHUNK_OVERLAP, breaks={start for _, start in outline})
        if pages is not None
        else [(chunk, None) for chunk in chunk_text(text, overlap=CHUNK_OVERLAP)]
    )
    start_pages = [page for _, page in pieces]
    chunks = [
        DocumentChunk(
            chunk_id=generate_chunk_id(document_id, index),
            chunk_index=index,
            text=chunk,
        )
        for index, (chunk, _) in enumerate(pieces)
    ]
    topics = assign_topics(
        [chunk.text for chunk in chunks], start_pages, outline
    )

    response = DocumentUploadResponse(
        document_id=document_id,
        filename=filename,
        content_type=content_type,
        size_bytes=size_bytes,
        text=text,
        character_count=len(text),
        chunk_count=len(chunks),
        chunks=chunks,
    )

    # A PDF part is searched with "file name – chapter" before it (QASPER: the evidence
    # ranks higher). The stored text has no header: quotes and highlights match it.
    # The file name without ".pdf"; for a link, the last part of its path ("2105.03011").
    name = Path(urlsplit(filename or "").path).name
    title = name[:-4] if name.lower().endswith(".pdf") else name
    headers = [
        " – ".join(part for part in (title, "" if topic == WHOLE_SOURCE else topic) if part) if pdf else ""
        for topic in topics
    ]
    search_texts = [search_text(header, chunk.text) for header, chunk in zip(headers, chunks)]
    embeddings = []
    for start in range(0, len(chunks), EMBEDDING_BATCH_SIZE):
        embeddings += create_embeddings(search_texts[start : start + EMBEDDING_BATCH_SIZE])
    if len(embeddings) != len(chunks):
        raise HTTPException(status_code=502, detail="Embedding count mismatch")

    with user_lock(user_id):
        if account_deletions.get(user_id, 0) != request.state.account_deletions:
            raise HTTPException(status_code=404, detail="Account not found")
        check_source_cap(user_id)  # again: another upload may have saved meanwhile
        qdrant_client.upsert(
            collection_name=COLLECTION_NAME,
            points=[
                models.PointStruct(
                    id=generate_point_id(chunk.chunk_id),
                    vector=embedding,
                    payload={
                        "user_id": user_id,
                        "document_id": document_id,
                        "chunk_id": chunk.chunk_id,
                        "chunk_index": chunk.chunk_index,
                        "text": chunk.text,
                        "page": page,
                        "topic": topic,
                        **({"header": header} if header else {}),
                        # Document details live on the first chunk only.
                        **(
                            {
                                "filename": response.filename,
                                "content_type": response.content_type,
                                "size_bytes": response.size_bytes,
                                "character_count": response.character_count,
                                "chunk_count": response.chunk_count,
                                "document_text": text,
                                "topics": list(dict.fromkeys(topics)),
                                "has_file": pdf is not None,
                            }
                            if chunk.chunk_index == 0
                            else {}
                        ),
                    },
                )
                for chunk, embedding, page, topic, header in zip(chunks, embeddings, start_pages, topics, headers)
            ],
            wait=True,
        )
        # Every chunk gets a keyword point, also one with no words (an empty vector, never found),
        # so the start-up rebuild sees equal counts and does not run again (SPEC 28.14).
        qdrant_client.upsert(collection_name=KEYWORD_COLLECTION, points=[
            models.PointStruct(
                id=generate_point_id(chunk.chunk_id),
                vector={"bm25": document_vector(search_text)},
                payload={"user_id": user_id, "document_id": document_id, "chunk_id": chunk.chunk_id},
            )
            for chunk, search_text in zip(chunks, search_texts)
        ], wait=True)
        if pdf is not None:
            files_dir().mkdir(parents=True, exist_ok=True)
            pdf_path(document_id).write_bytes(pdf)

    return response


def document_filter(
    user_id: str, document_id: str | None = None, first_chunk: bool = False,
    document_ids: Collection[str] | None = None,
) -> models.Filter:
    # Every read of the vector store goes through this filter: one user never sees another's.
    conditions = [models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))]
    if document_id is not None:
        conditions.append(
            models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))
        )
    if document_ids is not None:
        conditions.append(
            models.FieldCondition(key="document_id", match=models.MatchAny(any=list(document_ids)))
        )
    if first_chunk:
        conditions.append(
            models.FieldCondition(key="chunk_index", match=models.MatchValue(value=0))
        )
    return models.Filter(must=conditions)


# Payload fields to read (SPEC 28.9): lists, counts and checks never load a source's full text.
ID_FIELDS = ["document_id"]
SUMMARY_FIELDS = list(DocumentSummary.model_fields)
SEARCH_FIELDS = ["document_id", "chunk_id", "chunk_index", "text", "page", "header"]
PROGRESS_FIELDS = ["chunk_id", "chunk_index", "topic", "filename"]


def scroll_payloads(scroll_filter: models.Filter, fields: list[str] | bool = True) -> list[dict]:
    payloads = []
    offset = None
    while True:
        points, offset = qdrant_client.scroll(
            collection_name=COLLECTION_NAME,
            scroll_filter=scroll_filter,
            limit=256,
            offset=offset,
            with_payload=fields,
            with_vectors=False,
        )
        payloads.extend(point.payload for point in points)
        if offset is None:
            return payloads


def document_payloads(user_id: str, document_id: str) -> list[dict]:
    payloads = scroll_payloads(document_filter(user_id, document_id))
    if not payloads:
        raise HTTPException(status_code=404, detail="Document not found")
    return sorted(payloads, key=lambda payload: payload["chunk_index"])


def study_payloads(payloads: list[dict]) -> list[dict]:
    """The parts of one source that count as study parts (not front or back matter)."""
    titles = list(dict.fromkeys(p["topic"] for p in payloads if p.get("topic")))
    kept = set(study_topics(titles, payloads[0]["filename"])) if payloads else set()
    return [p for p in payloads if not p.get("topic") or p["topic"] in kept]


@app.get("/documents")
def list_documents(request: Request) -> list[DocumentSummary]:
    user_id = user_id_of(request)
    modules = learning.document_modules(request.app.state.db_path, user_id)
    # Documents added before topics existed have no "topics" or "has_file".
    return [
        DocumentSummary(**{key: payload[key] for key in DocumentSummary.model_fields if key in payload})
        .model_copy(update={
            "topics": study_topics(payload.get("topics", []), payload["filename"]),
            "module_id": modules.get(payload["document_id"]),
        })
        for payload in scroll_payloads(document_filter(user_id, first_chunk=True), SUMMARY_FIELDS)
    ]


@app.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: str, request: Request) -> Response:
    user_id = user_id_of(request)
    if not scroll_payloads(document_filter(user_id, document_id, first_chunk=True), ID_FIELDS):
        raise HTTPException(status_code=404, detail="Document not found")

    with user_lock(user_id):  # a quiz being saved checks its sources under the same lock
        for collection in (COLLECTION_NAME, KEYWORD_COLLECTION):
            qdrant_client.delete(
                collection_name=collection,
                points_selector=document_filter(user_id, document_id),
                wait=True,
            )
        learning.delete_document_attempts(request.app.state.db_path, user_id, document_id)
        learning.delete_document_quizzes(request.app.state.db_path, user_id, document_id)
    learning.set_document_module(request.app.state.db_path, user_id, document_id, None)
    pdf_path(document_id).unlink(missing_ok=True)
    return Response(status_code=204)


@app.get("/documents/{document_id}/file")
def get_document_file(document_id: str, request: Request) -> FileResponse:
    path = pdf_path(document_id)
    # The ID is used in a file path, so only IDs this app makes are allowed.
    if (
        not is_document_id(document_id)
        or not scroll_payloads(document_filter(user_id_of(request), document_id, first_chunk=True), ID_FIELDS)
        or not path.is_file()
    ):
        raise HTTPException(status_code=404, detail="No PDF file for this document")
    headers = {"Cache-Control": "private, no-cache"}
    response = FileResponse(path, media_type="application/pdf", headers=headers)
    response.set_stat_headers(path.stat())  # FileResponse only sets the ETag when it is sent
    if request.headers.get("if-none-match") == response.headers["etag"]:
        return Response(status_code=304, headers=headers | {"ETag": response.headers["etag"]})
    return response


def is_document_id(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


@app.get("/chunks/{chunk_id}")
def get_chunk(chunk_id: str, request: Request) -> ChunkDetail:
    payloads = scroll_payloads(chunk_filter(user_id_of(request), chunk_id))
    if not payloads:
        raise HTTPException(status_code=404, detail="Chunk not found")
    return ChunkDetail(**{key: payloads[0].get(key) for key in ChunkDetail.model_fields})


def chunk_filter(user_id: str, chunk_id: str) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id)),
            models.FieldCondition(key="chunk_id", match=models.MatchValue(value=chunk_id)),
        ]
    )


@app.get("/documents/{document_id}")
def get_document(document_id: str, request: Request) -> DocumentDetail:
    user_id = user_id_of(request)
    payloads = document_payloads(user_id, document_id)
    first = payloads[0]
    return DocumentDetail(
        document_id=document_id,
        filename=first["filename"],
        content_type=first["content_type"],
        size_bytes=first["size_bytes"],
        text=first["document_text"],
        character_count=first["character_count"],
        chunk_count=first["chunk_count"],
        topics=study_topics(first.get("topics", []), first["filename"]),
        module_id=learning.document_modules(request.app.state.db_path, user_id).get(document_id),
        chunks=[
            DocumentChunk(
                chunk_index=payload["chunk_index"],
                text=payload["text"],
                chunk_id=payload["chunk_id"],
            )
            for payload in payloads
        ],
    )


MAX_MODULES_PER_USER = 20


def user_module(request: Request, module_id: str) -> dict:
    """The signed-in user's module, or 404 (also for another user's module)."""
    for module in learning.list_modules(request.app.state.db_path, user_id_of(request)):
        if module["module_id"] == module_id:
            return module
    raise HTTPException(status_code=404, detail="Module not found")


def module_document_ids(request: Request, module_id: str | None) -> set[str] | None:
    """The user's sources in the module; None (no filter) without a module_id; 404 for an unknown one."""
    if module_id is None:
        return None
    user_module(request, module_id)
    modules = learning.document_modules(request.app.state.db_path, user_id_of(request))
    return {document_id for document_id, module in modules.items() if module == module_id}


def check_module_name(request: Request, name: str, module_id: str | None = None) -> None:
    for module in learning.list_modules(request.app.state.db_path, user_id_of(request)):
        if module["module_id"] != module_id and module["name"].casefold() == name.casefold():
            raise HTTPException(status_code=409, detail="A module with this name exists")


@app.get("/modules")
def list_modules(request: Request) -> list[dict]:
    return learning.list_modules(request.app.state.db_path, user_id_of(request))


@app.post("/modules", status_code=201)
def create_module(body: ModuleCreate, request: Request) -> dict:
    db_path, user_id = request.app.state.db_path, user_id_of(request)
    check_module_name(request, body.name)
    if len(learning.list_modules(db_path, user_id)) >= MAX_MODULES_PER_USER:
        raise HTTPException(status_code=400, detail=f"At most {MAX_MODULES_PER_USER} modules")
    exam_date = body.exam_date.isoformat() if body.exam_date else None
    module_id = learning.create_module(db_path, user_id, body.name, exam_date)
    return {"module_id": module_id, "name": body.name, "exam_date": exam_date, "document_count": 0}


@app.patch("/modules/{module_id}")
def update_module(module_id: str, body: ModuleUpdate, request: Request) -> dict:
    user_module(request, module_id)
    # Only the fields that were sent change; `exam_date: null` clears the date.
    changes = body.model_dump(include=body.model_fields_set)
    if changes.get("name") is None:
        changes.pop("name", None)
    else:
        check_module_name(request, changes["name"], module_id)
    if changes.get("exam_date"):
        changes["exam_date"] = changes["exam_date"].isoformat()
    learning.update_module(request.app.state.db_path, user_id_of(request), module_id, changes)
    return user_module(request, module_id)


@app.delete("/modules/{module_id}", status_code=204)
def delete_module(module_id: str, request: Request) -> Response:
    user_module(request, module_id)
    learning.delete_module(request.app.state.db_path, user_id_of(request), module_id)
    return Response(status_code=204)


@app.put("/documents/{document_id}/module", status_code=204)
def set_document_module(document_id: str, body: DocumentModule, request: Request) -> Response:
    user_id = user_id_of(request)
    if not scroll_payloads(document_filter(user_id, document_id, first_chunk=True), ID_FIELDS):
        raise HTTPException(status_code=404, detail="Document not found")
    if body.module_id is not None:
        user_module(request, body.module_id)
    learning.set_document_module(request.app.state.db_path, user_id, document_id, body.module_id)
    return Response(status_code=204)


@app.get("/search")
def search_documents(
    request: Request,
    query: str = Query(min_length=1),
    limit: int = Query(default=5, ge=1, le=20),
) -> list[SearchResult]:
    results: list[SearchResult] = []

    for payload in scroll_payloads(document_filter(user_id_of(request)), SEARCH_FIELDS):
        score = calculate_lexical_score(query, payload["text"])
        if score == 0:
            continue

        results.append(search_result(payload, float(score)))

    results.sort(key=lambda result: result.score, reverse=True)
    return results[:limit]


@app.get("/semantic-search")
def semantic_search(
    request: Request,
    query: str = Query(min_length=1, max_length=MAX_INPUT_CHARS),
    limit: int = Query(default=5, ge=1, le=20),
) -> list[SearchResult]:
    use_ai(request)
    return retrieve_semantic_results(query, limit, user_id_of(request))


def retrieve_semantic_results(
    query: str, limit: int, user_id: str, document_ids: Collection[str] | None = None
) -> list[SearchResult]:
    query_embedding = create_embeddings([query])[0]
    query_response = qdrant_client.query_points(
        collection_name=COLLECTION_NAME,
        query=query_embedding,
        query_filter=document_filter(user_id, document_ids=document_ids),
        limit=limit,
        with_payload=True,
    )

    return [search_result(point.payload, point.score) for point in query_response.points]


def search_result(payload: dict, score: float) -> SearchResult:
    return SearchResult(
        document_id=payload["document_id"],
        chunk_id=payload["chunk_id"],
        chunk_index=payload["chunk_index"],
        text=payload["text"],
        score=score,
        page=payload.get("page"),
        header=payload.get("header", ""),
    )


def search_text(header: str, text: str) -> str:
    return f"{header}\n{text}" if header else text


def retrieve_hybrid_results(
    query: str, limit: int, user_id: str, document_ids: Collection[str] | None = None
) -> list[SearchResult]:
    """Meaning search and keyword search, merged with reciprocal rank fusion.

    A cross-encoder then orders the best fused candidates, and that order is a
    third vote in the fusion. No part is dropped for a low score: on QASPER,
    every score floor lost evidence (README: Retrieval measurements).
    `document_ids` keeps the search inside those sources (one module).
    """
    candidates = limit * CANDIDATES_PER_RESULT
    dense = retrieve_semantic_results(query, candidates, user_id, document_ids)
    keyword_ranking: list[str] = []
    keywords = query_vector(query)
    if keywords.indices:
        hits = qdrant_client.query_points(
            collection_name=KEYWORD_COLLECTION, query=keywords, using="bm25",
            query_filter=document_filter(user_id, document_ids=document_ids),
            limit=candidates, with_payload=True,
        ).points
        keyword_ranking = [hit.payload["chunk_id"] for hit in hits]
    rankings = [[result.chunk_id for result in dense], keyword_ranking]
    top = list(reciprocal_rank_fusion(rankings))[:max(limit, RERANK_CANDIDATES)]
    found = {result.chunk_id: result for result in dense}
    # A chunk found only by keywords: read its text from the main collection.
    missing = [chunk_id for chunk_id in top if chunk_id not in found]
    if missing:
        for point in qdrant_client.retrieve(
            collection_name=COLLECTION_NAME,
            ids=[generate_point_id(chunk_id) for chunk_id in missing],
            with_payload=True,
        ):
            if point.payload.get("user_id") == user_id:
                found[point.payload["chunk_id"]] = search_result(point.payload, 0.0)
    candidates = [chunk_id for chunk_id in top if chunk_id in found]
    scores = dict(zip(candidates, rerank_scores(query, [search_text(found[chunk_id].header, found[chunk_id].text) for chunk_id in candidates])))
    best = fuse_with_rerank(rankings, scores, limit)
    return [found[chunk_id].model_copy(update={"score": score}) for chunk_id, score in best]


@app.post("/answers")
def answer_question(body: AnswerRequest, request: Request) -> AnswerResponse:
    db_path = request.app.state.db_path
    user_id = user_id_of(request)
    document_ids = module_document_ids(request, body.module_id)
    use_ai(request)
    search_question = body.question
    if body.use_chat_history:
        history = learning.chat_messages(db_path, user_id, HISTORY_MESSAGES)
        if history:
            search_question = rewrite_question(
                body.question,
                [{"question": m["question"], "answer": m["answer"][:500]} for m in history],
            )
    response = build_answer(search_question, body.limit, user_id, document_ids)
    learning.save_chat_message(
        db_path, user_id, body.question, response.answer,
        response.insufficient_context, [c.model_dump() for c in response.citations],
    )
    return response


def build_answer(
    question: str, limit: int, user_id: str, document_ids: Collection[str] | None = None
) -> AnswerResponse:
    # An empty module has nothing to search: no paid embedding or answer call.
    if document_ids is not None and not document_ids:
        return insufficient_context_response()
    semantic_results = retrieve_hybrid_results(question, limit, user_id, document_ids)
    if not semantic_results:
        return insufficient_context_response()

    generated_answer = generate_answer(
        question,
        [
            AnswerSource(chunk_id=result.chunk_id, text=result.text)
            for result in semantic_results
        ],
    )
    if generated_answer is None:
        raise HTTPException(status_code=502, detail="Answer generation failed")

    if not generated_answer.has_sufficient_context:
        return insufficient_context_response()

    results_by_chunk_id = {
        result.chunk_id: result
        for result in semantic_results
    }
    cited_chunk_ids = list(dict.fromkeys(generated_answer.cited_chunk_ids))
    if not cited_chunk_ids or any(
        chunk_id not in results_by_chunk_id
        for chunk_id in cited_chunk_ids
    ):
        raise HTTPException(status_code=502, detail="Answer contained invalid citations")

    return AnswerResponse(
        answer=generated_answer.answer,
        insufficient_context=False,
        citations=[
            results_by_chunk_id[chunk_id]
            for chunk_id in cited_chunk_ids
        ],
    )


def insufficient_context_response() -> AnswerResponse:
    return AnswerResponse(
        answer=INSUFFICIENT_CONTEXT_ANSWER,
        insufficient_context=True,
        citations=[],
    )


def mode_payloads(payloads: list[dict], request: QuizRequest, latest: dict[str, int]) -> list[dict]:
    """The chunks of one source that the mode allows, in reading order."""
    if request.mode == "topic":
        return [p for p in payloads if p.get("topic") == request.topic]
    if request.mode in ("new", "deep"):
        return [p for p in payloads if p["chunk_id"] not in latest]
    if request.mode == "weak":
        return [p for p in payloads if latest.get(p["chunk_id"], 2) < 2]
    return payloads


def share_parts(sizes: list[int], limit: int) -> list[int]:
    """How many chunks each source gives to one quiz.

    `sizes`: the chunks each source has for this quiz (all 1 or more).
    Returns one number per source: each at most its size, together at most `limit`.
    """
    # Equal shares; what a small source cannot use goes back to the bigger ones.
    shares = [0] * len(sizes)
    left = limit
    open_sources = list(range(len(sizes)))
    while left and open_sources:
        each = max(1, left // len(open_sources))
        for i in list(open_sources):
            give = min(each, sizes[i] - shares[i], left)
            shares[i] += give
            left -= give
            if shares[i] == sizes[i]:
                open_sources.remove(i)
            if not left:
                break
    return shares


def quiz_payloads(per_source: list[list[dict]], request: QuizRequest) -> list[dict]:
    """The chunks a quiz may ask about (at most QUIZ_MAX_CHUNKS), from one or more sources."""
    per_source = [payloads for payloads in per_source if payloads]
    if not per_source:
        if request.mode == "topic":
            raise HTTPException(status_code=400, detail="This source has no such topic")
        if request.mode == "weak":
            raise HTTPException(status_code=400, detail="No weak spots yet: no wrong or partly right answers.")
        raise HTTPException(
            status_code=400,
            detail="Every part has been quizzed. Try weak spots or the whole source.",
        )
    chosen = []
    for payloads, share in zip(per_source, share_parts([len(p) for p in per_source], QUIZ_MAX_CHUNKS)):
        # deep: the next unread parts, in reading order. Other modes: spread over the source.
        chosen += payloads[:share] if request.mode == "deep" else spread_evenly(payloads, share)
    return chosen


def verified_quote(quote: str | None, text: str) -> str | None:
    """The quote only if it really is in the chunk (spaces may differ)."""
    if not quote:
        return None
    quote = " ".join(quote.split())
    if not quote or len(quote) > MAX_QUOTE_CHARS or quote not in " ".join(text.split()):
        return None
    return quote


@app.post("/documents/{document_id}/quiz")
def create_quiz(document_id: str, body: QuizRequest, request: Request) -> QuizResponse:
    return make_quiz([document_id], body, request)


@app.post("/quiz")
def create_sources_quiz(body: SourcesQuizRequest, request: Request) -> QuizResponse:
    """One quiz over one or more sources."""
    return make_quiz(list(dict.fromkeys(body.document_ids)), body, request)


def make_quiz(document_ids: list[str], body: QuizRequest, request: Request) -> QuizResponse:
    if body.mode == "topic" and not body.topic:
        raise HTTPException(status_code=422, detail="Choose a topic")
    if body.mode == "topic" and len(document_ids) > 1:
        raise HTTPException(status_code=422, detail="A topic quiz uses one source")
    user_id = user_id_of(request)
    db_path = request.app.state.db_path
    payloads = quiz_payloads([
        mode_payloads(
            study_payloads(document_payloads(user_id, document_id)), body,
            learning.latest_score_per_chunk(db_path, user_id, document_id),
        )
        for document_id in document_ids
    ], body)
    count = body.count or len(payloads)
    use_ai(request)
    quiz = generate_quiz(
        [AnswerSource(chunk_id=p["chunk_id"], text=p["text"]) for p in payloads],
        count,
        body.depth,
    )
    if quiz is None:
        raise HTTPException(status_code=502, detail="Quiz generation failed")

    by_id = {payload["chunk_id"]: payload for payload in payloads}
    if len(quiz.questions) != count or any(
        question.chunk_id not in by_id
        # An internal ID in the question text means the model ignored the rules.
        or any(document_id in question.question for document_id in document_ids)
        for question in quiz.questions
    ):
        raise HTTPException(status_code=502, detail="Quiz was invalid")
    items = [
        QuizItem(
            question=question.question,
            chunk_id=question.chunk_id,
            document_id=by_id[question.chunk_id]["document_id"],
            quote=verified_quote(question.quote, by_id[question.chunk_id]["text"]),
            key_points=[cut_key_point(point) for point in question.key_points[:5]],
            page=by_id[question.chunk_id].get("page"),
            topic=by_id[question.chunk_id].get("topic"),
        )
        for question in quiz.questions
    ]
    # A source may have been deleted while the model wrote the quiz (SPEC 28.12).
    with user_lock(user_id):
        if any(not scroll_payloads(document_filter(user_id, document_id, first_chunk=True), ID_FIELDS)
               for document_id in document_ids):
            raise HTTPException(status_code=404, detail="Source not found")
        quiz_id = learning.save_quiz(
            db_path, user_id, document_ids, [item.model_dump() for item in items]
        )
    return QuizResponse(quiz_id=quiz_id, questions=items)


def cut_key_point(point: str) -> str:
    """At most MAX_KEY_POINT_CHARS, cut at the last space that fits (a hard cut if none)."""
    if len(point) <= MAX_KEY_POINT_CHARS:
        return point
    head, _, _ = point[:MAX_KEY_POINT_CHARS + 1].rpartition(" ")
    return head.rstrip() or point[:MAX_KEY_POINT_CHARS]


@app.get("/quiz/{quiz_id}")
def get_quiz(quiz_id: str, request: Request) -> dict:
    stored = learning.get_quiz(request.app.state.db_path, user_id_of(request), quiz_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    return stored


@app.post("/quiz/grade")
def grade_quiz_answer(body: GradeRequest, request: Request) -> GradeResult:
    user_id = user_id_of(request)
    payloads = scroll_payloads(chunk_filter(user_id, body.chunk_id))
    if not payloads:
        raise HTTPException(status_code=404, detail="Chunk not found")

    # Checked before the paid call: a quiz ID that is not the user's saves nothing.
    if body.quiz_id and learning.get_quiz(request.app.state.db_path, user_id, body.quiz_id) is None:
        raise HTTPException(status_code=404, detail="Quiz not found")

    use_ai(request)
    result = grade_answer(body.question, payloads[0]["text"], body.answer, body.key_points)
    if result is None:
        raise HTTPException(status_code=502, detail="Grading failed")
    # The document or quiz may have been deleted while the model was grading.
    if not scroll_payloads(chunk_filter(user_id, body.chunk_id)):
        raise HTTPException(status_code=404, detail="Chunk not found")
    if body.quiz_id and learning.get_quiz(request.app.state.db_path, user_id, body.quiz_id) is None:
        raise HTTPException(status_code=404, detail="Quiz not found")
    learning.save_attempt(
        request.app.state.db_path, user_id, payloads[0]["document_id"], body.chunk_id,
        body.question, body.answer, result.score, result.feedback, result.missing_points,
        body.quote, body.key_points, body.quiz_id, body.confidence,
    )
    return result


@app.get("/review")
def review(
    request: Request, limit: int = Query(default=20, ge=1, le=100), module_id: str | None = None
) -> list[ReviewItem]:
    document_ids = module_document_ids(request, module_id)
    return learning.review_items(request.app.state.db_path, user_id_of(request), limit, document_ids)


@app.get("/history")
def history(
    request: Request,
    score: int | None = Query(default=None, ge=0, le=2),
    limit: int = Query(default=100, ge=1, le=200),
    module_id: str | None = None,
) -> list[ReviewItem]:
    document_ids = module_document_ids(request, module_id)
    return learning.history_items(request.app.state.db_path, user_id_of(request), score, limit, document_ids)


@app.get("/calibration")
def calibration(request: Request, module_id: str | None = None) -> dict:
    document_ids = module_document_ids(request, module_id)
    return learning.calibration(request.app.state.db_path, user_id_of(request), document_ids)


@app.get("/chat")
def get_chat(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> list[ChatMessage]:
    return learning.chat_messages(request.app.state.db_path, user_id_of(request), limit)


@app.delete("/chat", status_code=204)
def clear_chat(request: Request) -> Response:
    learning.clear_chat(request.app.state.db_path, user_id_of(request))
    return Response(status_code=204)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@app.get("/due")
def due_questions(
    request: Request, limit: int = Query(default=20, ge=1, le=100), module_id: str | None = None
) -> DueResponse:
    """Spaced repetition: questions whose next review time has come, most overdue first."""
    document_ids = module_document_ids(request, module_id)
    now = utc_now()
    db_path, user_id = request.app.state.db_path, user_id_of(request)
    items = learning.schedule(db_path, user_id, learning.exam_dates(db_path, user_id), document_ids,
                              learning.get_review_settings(db_path, user_id))
    due = [item for item in items if item["due_at"] <= now]
    later = [item["due_at"] for item in items if item["due_at"] > now]
    return DueResponse(items=due[:limit], due_count=len(due), next_due_at=min(later, default=None))


class ReviewSettingsBody(BaseModel):
    # Types only. Limits and order are checked in the endpoint, so NaN and Infinity are
    # refused with our own message and the bad float is never echoed in a JSON reply.
    model_config = ConfigDict(strict=True)
    pace: Literal["more", "normal", "less"]
    partly_days: int
    first_days: int
    second_days: int
    start_ease: float
    max_days: int


REVIEW_LABELS = {"partly_days": "Partly right (days)", "first_days": "First correct (days)",
                 "second_days": "Second correct (days)", "start_ease": "Starting ease",
                 "max_days": "Longest gap (days)"}


def review_settings_reply(settings: learning.ReviewSettings) -> dict:
    return {
        "settings": settings._asdict(),
        "defaults": learning.DEFAULT_REVIEW_SETTINGS._asdict(),
        "limits": {**learning.REVIEW_LIMITS, "pace": list(learning.PACE_FACTORS)},
    }


@app.get("/review-settings")
def get_review_settings(request: Request) -> dict:
    return review_settings_reply(learning.get_review_settings(request.app.state.db_path, user_id_of(request)))


@app.put("/review-settings")
async def put_review_settings(request: Request) -> dict:
    # Read the body here: FastAPI's own 422 reply would echo NaN back as JSON and fail with a 500.
    try:
        body = ReviewSettingsBody.model_validate(await request.json())
    except ValidationError as error:
        labels = {**REVIEW_LABELS, "pace": "Review pace"}
        fields = sorted({labels.get(str(e["loc"][0]), "a setting") for e in error.errors() if e["loc"]})
        raise HTTPException(422, "Review settings need valid values for: " + ", ".join(fields or ["all six fields"]) + ".")
    except (ValueError, RecursionError):  # not JSON, or nested too deep
        raise HTTPException(422, "Review settings must be a JSON object.")
    for name, (low, high) in learning.REVIEW_LIMITS.items():
        if not low <= getattr(body, name) <= high:  # also false for NaN
            raise HTTPException(422, f"{REVIEW_LABELS[name]} must be from {low} to {high}.")
    if not body.first_days <= body.second_days <= body.max_days:
        raise HTTPException(422, f"{REVIEW_LABELS['second_days']} must be at least {REVIEW_LABELS['first_days']}, "
                                 f"and {REVIEW_LABELS['max_days']} must be at least {REVIEW_LABELS['second_days']}.")
    settings = learning.ReviewSettings(**body.model_dump())
    learning.save_review_settings(request.app.state.db_path, user_id_of(request), settings)
    return review_settings_reply(settings)


def mastery(chunk_ids: list[str], latest: dict[str, int]) -> float:
    # A part never answered counts as 0, so mastery also needs coverage.
    return sum(latest.get(chunk_id, 0) for chunk_id in chunk_ids) / (2 * len(chunk_ids))


@app.get("/progress")
def progress(request: Request, module_id: str | None = None) -> list[ProgressItem]:
    document_ids = module_document_ids(request, module_id)
    db_path = request.app.state.db_path
    user_id = user_id_of(request)
    items = []
    for row in learning.progress_items(db_path, user_id, document_ids):
        all_payloads = sorted(
            scroll_payloads(document_filter(user_id, row["document_id"]), PROGRESS_FIELDS),
            key=lambda p: p["chunk_index"],
        )
        first = all_payloads[0] if all_payloads else {}
        payloads = study_payloads(all_payloads)
        latest = learning.latest_score_per_chunk(db_path, user_id, row["document_id"])
        topics: dict[str, list[str]] = {}
        for payload in payloads:
            topics.setdefault(payload.get("topic") or WHOLE_SOURCE, []).append(payload["chunk_id"])
        chunk_ids = [payload["chunk_id"] for payload in payloads]
        covered = sum(chunk_id in latest for chunk_id in chunk_ids)
        counts = learning.question_counts(db_path, user_id, row["document_id"])
        items.append(ProgressItem(
            **row,
            filename=first.get("filename"),
            chunk_count=len(chunk_ids),
            covered_chunks=covered,
            coverage=covered / len(chunk_ids) if chunk_ids else 0.0,
            mastery=mastery(chunk_ids, latest) if chunk_ids else 0.0,
            questions_mastered=counts["mastered"],
            questions_to_review=counts["to_review"],
            weak_parts=sum(latest.get(chunk_id, 2) < 2 for chunk_id in chunk_ids),
            topics=[
                TopicProgress(
                    title=title,
                    chunk_count=len(ids),
                    covered_chunks=sum(chunk_id in latest for chunk_id in ids),
                    mastery=mastery(ids, latest),
                )
                for title, ids in topics.items()
            ],
        ))
    return items


class McpApp:
    """Forwards to the MCP app built at start-up (it needs PUBLIC_URL, read then)."""

    async def __call__(self, scope, receive, send) -> None:
        await app.state.mcp_app(scope, receive, send)


app.router.routes += [Route(path, McpApp(), include_in_schema=False) for path in MCP_PATHS]

from app import mcp_tools  # noqa: E402  (it calls this module's functions)
