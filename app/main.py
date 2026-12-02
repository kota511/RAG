import base64
import binascii
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from email.message import Message
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
import openai
from pydantic import BaseModel, Field
from qdrant_client import models

from app.answers import AnswerSource, generate_answer
from app.documents import (
    calculate_lexical_score,
    chunk_text,
    extract_text_from_bytes,
    extract_text_from_html,
    extract_text_from_pdf,
    generate_chunk_id,
    generate_document_id,
)
from app import learning
from app.embeddings import create_embeddings
from app.quiz import GeneratedQuiz, GradeResult, generate_quiz, grade_answer
from app.sources import fetch_page, fetch_youtube_transcript
from app.vector_store import (
    COLLECTION_NAME,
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
INDEX_PAGE = Path(__file__).parent / "static" / "index.html"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if not os.getenv("APP_PASSWORD"):
        raise RuntimeError("APP_PASSWORD must be set")
    app.state.db_path = os.getenv("STUDY_DB_PATH", "data/study.db")
    learning.init_db(app.state.db_path)
    try:
        ensure_collection(qdrant_client)
        yield
    finally:
        qdrant_client.close()


app = FastAPI(title="RAG API", lifespan=lifespan)


@app.exception_handler(openai.OpenAIError)
async def openai_error(request: Request, error: openai.OpenAIError) -> JSONResponse:
    return JSONResponse({"detail": "The AI service failed. Try again later."}, status_code=502)


@app.middleware("http")
async def require_password(request: Request, call_next):
    # A middleware also covers /docs, /redoc and /openapi.json, and runs before validation.
    if request.url.path != "/health":
        try:
            scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
            if scheme.lower() != "basic":
                raise ValueError
            _, _, password = base64.b64decode(encoded, validate=True).partition(b":")
        except (ValueError, binascii.Error):
            password = None
        expected = os.environ["APP_PASSWORD"].encode()
        if password is None or not secrets.compare_digest(password, expected):
            return JSONResponse(
                {"detail": "Not authenticated"},
                status_code=401,
                headers={"WWW-Authenticate": "Basic"},
            )
    # Cross-site check: a browser sends Origin on these methods; it must name this host and port.
    # "Origin: null" has no host, so it is refused too.
    origin = request.headers.get("origin")
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and origin is not None:
        origin_host = urlsplit(origin).netloc.lower()
        if not origin_host or origin_host != request.headers.get("host", "").lower():
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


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


class LinkRequest(BaseModel):
    url: str = Field(min_length=1)


class SearchResult(BaseModel):
    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    score: float


class DocumentSummary(BaseModel):
    document_id: str
    filename: str | None
    content_type: str | None
    size_bytes: int
    character_count: int
    chunk_count: int


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1)
    limit: int = Field(default=5, ge=1, le=20)


class AnswerResponse(BaseModel):
    answer: str
    insufficient_context: bool
    citations: list[SearchResult]


class ChatMessage(AnswerResponse):
    question: str
    asked_at: str


class QuizRequest(BaseModel):
    count: int = Field(ge=1, le=10)


class GradeRequest(BaseModel):
    question: str = Field(min_length=1)
    chunk_id: str
    answer: str = Field(pattern=r"\S")  # at least one character that is not a space


class ReviewItem(BaseModel):
    question: str
    chunk_id: str
    document_id: str
    score: int
    answer: str
    feedback: str
    attempted_at: str
    attempt_count: int


class ProgressItem(BaseModel):
    document_id: str
    filename: str | None
    attempt_count: int
    average_score: float
    latest_attempt_at: str


@app.get("/", include_in_schema=False)
def index_page() -> FileResponse:
    return FileResponse(INDEX_PAGE)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


def read_pdf(contents: bytes) -> str:
    try:
        text = extract_text_from_pdf(contents)
    except Exception as error:  # pypdf raises many error types, not only PyPdfError
        raise HTTPException(status_code=400, detail="File is not a readable PDF") from error
    if not text:
        raise HTTPException(
            status_code=400,
            detail="PDF has no text (scanned pages are not supported). Upload a text file instead.",
        )
    return text


def read_text(contents: bytes) -> str:
    try:
        text = extract_text_from_bytes(contents)
    except UnicodeDecodeError as error:
        raise HTTPException(status_code=400, detail="File must be valid UTF-8") from error
    if not text.strip():
        raise HTTPException(status_code=400, detail="File is empty")
    return text


@app.post("/documents")
def upload_document(file: UploadFile = File(...)) -> DocumentUploadResponse:
    if file.content_type not in ("text/plain", "application/pdf"):
        raise HTTPException(status_code=415, detail="Unsupported file type")

    if file.size > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File is too large")

    contents = file.file.read()
    if file.content_type == "application/pdf":
        text = read_pdf(contents)
    else:
        text = read_text(contents)

    return index_document(text, file.filename, file.content_type, len(contents))


@app.post("/documents/url")
def add_web_page(request: LinkRequest) -> DocumentUploadResponse:
    contents, content_type = fetch_page(request.url)
    header = Message()
    header["content-type"] = content_type
    media_type = content_type.split(";")[0].strip().lower()
    if media_type == "application/pdf":
        text = read_pdf(contents)
    elif media_type == "text/plain":
        text = read_text(contents)
    elif media_type in ("", "text/html"):
        media_type = "text/html"
        text = extract_text_from_html(contents, header.get_content_charset())
        if not text:
            raise HTTPException(status_code=400, detail="Page has no readable text")
    else:
        raise HTTPException(status_code=415, detail="Unsupported page type")
    return index_document(text, request.url, media_type, len(contents))


@app.post("/documents/youtube")
def add_youtube_video(request: LinkRequest) -> DocumentUploadResponse:
    text = fetch_youtube_transcript(request.url)
    return index_document(text, request.url, "text/plain", len(text.encode()))


def index_document(
    text: str, filename: str | None, content_type: str | None, size_bytes: int
) -> DocumentUploadResponse:
    document_id = generate_document_id()
    chunks = [
        DocumentChunk(
            chunk_id=generate_chunk_id(document_id, index),
            chunk_index=index,
            text=chunk,
        )
        for index, chunk in enumerate(
            chunk_text(text)
        )
    ]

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

    embeddings = []
    for start in range(0, len(chunks), EMBEDDING_BATCH_SIZE):
        batch = chunks[start : start + EMBEDDING_BATCH_SIZE]
        embeddings += create_embeddings([chunk.text for chunk in batch])
    if len(embeddings) != len(chunks):
        raise HTTPException(status_code=502, detail="Embedding count mismatch")

    qdrant_client.upsert(
        collection_name=COLLECTION_NAME,
        points=[
            models.PointStruct(
                id=generate_point_id(chunk.chunk_id),
                vector=embedding,
                payload={
                    "document_id": document_id,
                    "chunk_id": chunk.chunk_id,
                    "chunk_index": chunk.chunk_index,
                    "text": chunk.text,
                    # Document details live on the first chunk only.
                    **(
                        {
                            "filename": response.filename,
                            "content_type": response.content_type,
                            "size_bytes": response.size_bytes,
                            "character_count": response.character_count,
                            "chunk_count": response.chunk_count,
                            "document_text": text,
                        }
                        if chunk.chunk_index == 0
                        else {}
                    ),
                },
            )
            for chunk, embedding in zip(chunks, embeddings)
        ],
        wait=True,
    )

    return response


def document_filter(document_id: str | None = None, first_chunk: bool = False) -> models.Filter:
    conditions = []
    if document_id is not None:
        conditions.append(
            models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))
        )
    if first_chunk:
        conditions.append(
            models.FieldCondition(key="chunk_index", match=models.MatchValue(value=0))
        )
    return models.Filter(must=conditions)


def scroll_payloads(scroll_filter: models.Filter) -> list[dict]:
    payloads = []
    offset = None
    while True:
        points, offset = qdrant_client.scroll(
            collection_name=COLLECTION_NAME,
            scroll_filter=scroll_filter,
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        payloads.extend(point.payload for point in points)
        if offset is None:
            return payloads


def document_payloads(document_id: str) -> list[dict]:
    payloads = scroll_payloads(document_filter(document_id))
    if not payloads:
        raise HTTPException(status_code=404, detail="Document not found")
    return sorted(payloads, key=lambda payload: payload["chunk_index"])


@app.get("/documents")
def list_documents() -> list[DocumentSummary]:
    return [
        DocumentSummary(**{key: payload[key] for key in DocumentSummary.model_fields})
        for payload in scroll_payloads(document_filter(first_chunk=True))
    ]


@app.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: str, request: Request) -> Response:
    if not scroll_payloads(document_filter(document_id, first_chunk=True)):
        raise HTTPException(status_code=404, detail="Document not found")

    qdrant_client.delete(
        collection_name=COLLECTION_NAME,
        points_selector=document_filter(document_id),
        wait=True,
    )
    learning.delete_document_attempts(request.app.state.db_path, document_id)
    return Response(status_code=204)


@app.get("/documents/{document_id}")
def get_document(document_id: str) -> DocumentUploadResponse:
    payloads = document_payloads(document_id)
    first = payloads[0]
    return DocumentUploadResponse(
        document_id=document_id,
        filename=first["filename"],
        content_type=first["content_type"],
        size_bytes=first["size_bytes"],
        text=first["document_text"],
        character_count=first["character_count"],
        chunk_count=first["chunk_count"],
        chunks=[
            DocumentChunk(
                chunk_index=payload["chunk_index"],
                text=payload["text"],
                chunk_id=payload["chunk_id"],
            )
            for payload in payloads
        ],
    )


@app.get("/search")
def search_documents(
    query: str = Query(min_length=1),
    limit: int = Query(default=5, ge=1, le=20),
) -> list[SearchResult]:
    results: list[SearchResult] = []

    for payload in scroll_payloads(models.Filter()):
        score = calculate_lexical_score(query, payload["text"])
        if score == 0:
            continue

        results.append(
            SearchResult(
                document_id=payload["document_id"],
                chunk_id=payload["chunk_id"],
                chunk_index=payload["chunk_index"],
                text=payload["text"],
                score=float(score),
            )
        )

    results.sort(key=lambda result: result.score, reverse=True)
    return results[:limit]


@app.get("/semantic-search")
def semantic_search(
    query: str = Query(min_length=1),
    limit: int = Query(default=5, ge=1, le=20),
) -> list[SearchResult]:
    return retrieve_semantic_results(query, limit)


def retrieve_semantic_results(query: str, limit: int) -> list[SearchResult]:
    query_embedding = create_embeddings([query])[0]
    query_response = qdrant_client.query_points(
        collection_name=COLLECTION_NAME,
        query=query_embedding,
        limit=limit,
        with_payload=True,
    )

    return [
        SearchResult(
            document_id=point.payload["document_id"],
            chunk_id=point.payload["chunk_id"],
            chunk_index=point.payload["chunk_index"],
            text=point.payload["text"],
            score=point.score,
        )
        for point in query_response.points
    ]


@app.post("/answers")
def answer_question(body: AnswerRequest, request: Request) -> AnswerResponse:
    response = build_answer(body)
    learning.save_chat_message(
        request.app.state.db_path, body.question, response.answer,
        response.insufficient_context, [c.model_dump() for c in response.citations],
    )
    return response


def build_answer(request: AnswerRequest) -> AnswerResponse:
    semantic_results = retrieve_semantic_results(
        request.question,
        request.limit,
    )
    if not semantic_results:
        return insufficient_context_response()

    generated_answer = generate_answer(
        request.question,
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


@app.post("/documents/{document_id}/quiz")
def create_quiz(document_id: str, request: QuizRequest) -> GeneratedQuiz:
    payloads = document_payloads(document_id)
    n = len(payloads)
    if n > QUIZ_MAX_CHUNKS:
        # Spread evenly, always keeping the first and last chunk.
        payloads = [
            payloads[round(i * (n - 1) / (QUIZ_MAX_CHUNKS - 1))] for i in range(QUIZ_MAX_CHUNKS)
        ]
    quiz = generate_quiz(
        [AnswerSource(chunk_id=p["chunk_id"], text=p["text"]) for p in payloads],
        request.count,
    )
    if quiz is None:
        raise HTTPException(status_code=502, detail="Quiz generation failed")

    chunk_ids = {payload["chunk_id"] for payload in payloads}
    if len(quiz.questions) != request.count or any(
        question.chunk_id not in chunk_ids for question in quiz.questions
    ):
        raise HTTPException(status_code=502, detail="Quiz was invalid")
    return quiz


@app.post("/quiz/grade")
def grade_quiz_answer(body: GradeRequest, request: Request) -> GradeResult:
    chunk_filter = models.Filter(
        must=[
            models.FieldCondition(
                key="chunk_id", match=models.MatchValue(value=body.chunk_id)
            )
        ]
    )
    payloads = scroll_payloads(chunk_filter)
    if not payloads:
        raise HTTPException(status_code=404, detail="Chunk not found")

    result = grade_answer(body.question, payloads[0]["text"], body.answer)
    if result is None:
        raise HTTPException(status_code=502, detail="Grading failed")
    # The document may have been deleted while the model was grading.
    if not scroll_payloads(chunk_filter):
        raise HTTPException(status_code=404, detail="Chunk not found")
    learning.save_attempt(
        request.app.state.db_path, payloads[0]["document_id"], body.chunk_id,
        body.question, body.answer, result.score, result.feedback,
    )
    return result


@app.get("/review")
def review(request: Request, limit: int = Query(default=20, ge=1, le=100)) -> list[ReviewItem]:
    return learning.review_items(request.app.state.db_path, limit)


@app.get("/chat")
def get_chat(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> list[ChatMessage]:
    return learning.chat_messages(request.app.state.db_path, limit)


@app.delete("/chat", status_code=204)
def clear_chat(request: Request) -> Response:
    learning.clear_chat(request.app.state.db_path)
    return Response(status_code=204)


@app.get("/progress")
def progress(request: Request) -> list[ProgressItem]:
    filenames = {
        payload["document_id"]: payload["filename"]
        for payload in scroll_payloads(document_filter(first_chunk=True))
    }
    return [
        ProgressItem(filename=filenames.get(row["document_id"]), **row)
        for row in learning.progress_items(request.app.state.db_path)
    ]
