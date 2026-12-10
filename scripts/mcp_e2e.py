"""End-to-end check of the MCP server with the official MCP Python SDK client.

Starts the real app on 127.0.0.1 with a fake Google sign-in, fake AI and an
in-memory Qdrant (no paid calls), then lets the SDK client do what Claude does:
discover, register, sign in and approve, get tokens, list the tools and call
each one. It runs twice: the newest protocol ("auto") and the older handshake
("legacy", protocol 2025-11-25).

Run: uv run python scripts/mcp_e2e.py   (exit code 0 = every step passed)
"""
import asyncio
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

PORT = 8766
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(
    SESSION_SECRET="e2e-secret", GOOGLE_CLIENT_ID="fake", GOOGLE_CLIENT_SECRET="fake",
    OPENAI_API_KEY="sk-fake-not-used", PUBLIC_URL=BASE,
    STUDY_DB_PATH=str(Path(tempfile.mkdtemp()) / "study.db"),
)

import httpx2  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.responses import RedirectResponse  # noqa: E402
from qdrant_client import QdrantClient  # noqa: E402

import app.vector_store as vector_store  # noqa: E402

vector_store.create_qdrant_client = lambda: QdrantClient(location=":memory:")

import app.auth as auth  # noqa: E402
import app.main as main  # noqa: E402
from app.answers import GeneratedAnswer  # noqa: E402
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.auth import OAuthClientProvider  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata  # noqa: E402

# Fake AI: every text gets the same vector; answers cite the first source.
main.create_embeddings = lambda texts: [[1.0] + [0.0] * 1535 for _ in texts]
main.rerank_scores = lambda query, texts: [100.0 - i for i in range(len(texts))]
main.generate_answer = lambda q, sources: GeneratedAnswer(
    answer=f"Answer to: {q}", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id])
main.generate_quiz = lambda sources, count, depth="mixed": GeneratedQuiz(questions=[
    QuizQuestion(question=f"Question {i + 1}?", chunk_id=sources[i % len(sources)].chunk_id) for i in range(count)])
main.grade_answer = lambda question, source_text, answer, key_points=None: GradeResult(
    score=1, feedback="Partly right.", missing_points=["A detail"])


# Fake Google: the sign-in button signs in at once as a test student.
async def fake_redirect(request, redirect_uri):
    return RedirectResponse(str(redirect_uri))


async def fake_token(request):
    return {"userinfo": {"sub": "e2e-1", "email": "student@example.com", "email_verified": True, "name": "Sam"}}


auth.oauth.google.authorize_redirect = fake_redirect
auth.oauth.google.authorize_access_token = fake_token


class Browser:
    """The user's browser: follows redirects and keeps the session cookie.

    The cookie is Secure; a real browser sends it to http://127.0.0.1 (a
    trustworthy origin), Python's cookie jar does not, so it is kept by hand.
    """

    def __init__(self) -> None:
        self.http = httpx2.Client(follow_redirects=False)
        self.cookies: dict[str, str] = {}

    def send(self, method: str, url: str, **kwargs) -> httpx2.Response:
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}
        response = self.http.request(method, url, headers=headers, **kwargs)
        for line in response.headers.get_list("set-cookie"):
            name, _, rest = line.partition("=")
            self.cookies[name] = rest.split(";")[0]
        return response

    def follow(self, url: str, stop_at: str) -> httpx2.Response:
        """GET and follow redirects until the URL starts with `stop_at`; returns the last reply."""
        for _ in range(10):
            response = self.send("GET", url)
            location = response.headers.get("location")
            if location is None or location.startswith(stop_at):
                return response
            url = urljoin(url, location)
        raise RuntimeError("too many redirects")


def step(ok: bool, text: str) -> None:
    print(("PASS " if ok else "FAIL ") + text)
    if not ok:
        raise SystemExit(1)


async def run_client(browser: Browser, mode: str, document_id: str) -> None:
    redirect_uri = "http://127.0.0.1:8799/callback"  # never opened: the browser stops at it
    result: dict[str, str] = {}

    async def redirect_handler(authorize_url: str) -> None:
        # /authorize → consent page (the browser is signed in, so no Google step)
        reply = browser.follow(authorize_url, stop_at="never")
        step(reply.status_code == 200 and "Allow" in reply.text, f"[{mode}] consent page shown")
        request_id = parse_qs(urlsplit(str(reply.url)).query)["request"][0]
        allowed = browser.send("POST", f"{BASE}/oauth/consent", data={"request": request_id, "decision": "allow"})
        location = allowed.headers["location"]
        step(location.startswith(redirect_uri), f"[{mode}] Allow returns to the client's redirect URI")
        result.update({k: v[0] for k, v in parse_qs(urlsplit(location).query).items()})

    async def callback_handler() -> AuthorizationCodeResult:
        return AuthorizationCodeResult(code=result["code"], state=result.get("state"), iss=result.get("iss"))

    class Memory:
        tokens = client_info = None

        async def get_tokens(self):
            return self.tokens

        async def set_tokens(self, tokens):
            self.tokens = tokens

        async def get_client_info(self):
            return self.client_info

        async def set_client_info(self, info):
            self.client_info = info

    storage = Memory()
    oauth = OAuthClientProvider(
        server_url=f"{BASE}/mcp",
        client_metadata=OAuthClientMetadata(
            client_name=f"E2E client ({mode})", redirect_uris=[redirect_uri],
            grant_types=["authorization_code", "refresh_token"], response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=storage, redirect_handler=redirect_handler, callback_handler=callback_handler,
    )
    async with httpx2.AsyncClient(auth=oauth, timeout=30) as http:
        async with Client(streamable_http_client(f"{BASE}/mcp", http_client=http), mode=mode) as client:
            step(storage.tokens is not None and storage.tokens.refresh_token is not None,
                 f"[{mode}] OAuth done: access and refresh token")
            names = sorted(tool.name for tool in (await client.list_tools()).tools)
            step(names == ["ask_question", "grade_answer", "list_due_reviews", "list_sources", "make_quiz",
                           "search_sources"], f"[{mode}] tools listed: {', '.join(names)}")
            calls = [
                ("list_sources", {}),
                ("search_sources", {"query": "photosynthesis"}),
                ("ask_question", {"question": "What does photosynthesis make?"}),
                ("make_quiz", {"document_ids": [document_id], "count": 2}),
                ("list_due_reviews", {}),
            ]
            out = {}
            for name, arguments in calls:
                reply = await client.call_tool(name, arguments)
                out[name] = reply.structured_content or {}
                step(not reply.is_error and bool(out[name]), f"[{mode}] {name}: {str(out[name])[:90]}")
            question = out["make_quiz"]["questions"][0]
            reply = await client.call_tool("grade_answer", {
                "question": question["question"], "chunk_id": question["chunk_id"],
                "answer": "Plants make sugar from light.", "quiz_id": out["make_quiz"]["quiz_id"]})
            step(not reply.is_error and reply.structured_content["score"] == 1,
                 f"[{mode}] grade_answer: {str(reply.structured_content)[:90]}")
    clients = browser.send("GET", f"{BASE}/account/mcp-clients").json()
    step(any(c["client_name"] == f"E2E client ({mode})" for c in clients), f"[{mode}] listed in the profile's connected apps")


def main_check() -> None:
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            if httpx2.get(f"{BASE}/health").status_code == 200:
                break
        except httpx2.HTTPError:
            time.sleep(0.2)
    try:
        browser = Browser()
        signed_in = browser.follow(f"{BASE}/auth/login", stop_at="never")
        step(signed_in.status_code == 200 and "session" in browser.cookies, "fake Google sign-in in the browser")
        upload = browser.send("POST", f"{BASE}/documents", files={
            "file": ("notes.txt", b"Photosynthesis makes sugar and oxygen from light, water and carbon dioxide.", "text/plain")})
        step(upload.status_code == 200, "a source added through the web API")
        for mode in ("auto", "legacy"):
            asyncio.run(run_client(browser, mode, upload.json()["document_id"]))
        print("ALL PASSED")
    finally:
        server.should_exit = True


if __name__ == "__main__":
    main_check()
