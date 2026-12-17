# Shu: run locally

Requirements:

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)
- Node.js 22 or newer (to build the web page)
- Docker
- an OpenAI API key

```powershell
Copy-Item .env.example .env
uv sync --group dev --group benchmark
npm --prefix frontend ci
npm --prefix frontend run build
docker compose up -d qdrant
uv run --env-file .env uvicorn app.main:app --reload
```

The build writes the page to `app/static/dist/` (not in git). To work on the
page with instant reload, keep the API running and start the Vite dev server
with `npm --prefix frontend run dev`; it sends API calls to port 8765 (set
`API_URL` to change it).

Set `OPENAI_API_KEY`, `SESSION_SECRET`, `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` in `.env`; the application does not start without the
last three. The Google OAuth client needs the redirect URI
`http://localhost:8000/auth/callback` (see [DEPLOY.md](../DEPLOY.md)). Set
`SUPADATA_API_KEY` only if you want to add YouTube links. Leave
`QDRANT_API_KEY` empty locally. Open <http://localhost:8000/> and sign in with
Google; after that the interactive API documentation at
<http://localhost:8000/docs> works in the same browser.

`compose.yaml` reads `.env`, so create it before any `docker compose` command.
Qdrant is published only on `127.0.0.1:6333`.
