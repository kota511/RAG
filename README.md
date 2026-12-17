# Shu

[![CI](https://github.com/kota511/shu-study-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/kota511/shu-study-assistant/actions/workflows/ci.yml)

A study assistant that answers only from your own material. Add PDFs, web pages and YouTube videos; ask questions and get answers that cite the exact passage; take quizzes it writes and grades; review with spaced repetition.

Built solo. Live at **<https://56-228-49-39.sslip.io>** (sign in with Google).

![Shu's welcome page](docs/screenshot.png)

## Measured results

| What | Result |
|---|---|
| Answers judged correct (QASPER, 200 questions) | 75.0% (95% interval 68.6% to 80.5%) |
| Claims in answers that the retrieved text supports | 96.5% (653 claims) |
| AI judge agrees with blind hand marks | 88.3% (53 of 60) |
| Search puts the evidence in the top 8 passages (QASPER, 892 questions) | 89.8% |
| Rank of the first right document (HotpotQA, MRR@5) | 0.912 dense only, 0.968 hybrid + re-ranker |
| Unanswerable questions refused (weak point) | 50% (30 of 60) |

Methods, intervals and limits: [docs/benchmarks.md](docs/benchmarks.md).

## How it works

```text
PDF, web page, YouTube transcript
  -> sentence-aware chunks (with page and topic)
  -> OpenAI embeddings + BM25 keyword vectors in Qdrant
question -> dense search + keyword search -> rank fusion + re-ranker
  -> OpenAI answer -> every citation checked against the retrieved text
```

- **Hybrid search.** Embeddings miss exact names; keyword search misses paraphrases. Both run, and their rankings are merged, then re-ranked by a small cross-encoder on the CPU.
- **Checked citations.** A quote that is not really in the source is never shown.
- **Accounts.** Google sign-in. Every stored row and vector has a user ID, and a test checks that one user can never read another's data.
- **Limits.** 150 AI calls per user per day and 10 MB uploads, to cap cost.

Details: [docs/architecture.md](docs/architecture.md) · API: [docs/api.md](docs/api.md)

## Use Shu from Claude (MCP)

Shu is also a remote MCP server with OAuth 2.1, so Claude can search, quiz and grade from your sources. In Claude: Settings → Connectors → Add custom connector → `https://56-228-49-39.sslip.io/mcp`. Design: [docs/mcp.md](docs/mcp.md).

## Stack

Python, FastAPI, OpenAI, Qdrant · React 19, TypeScript, Tailwind CSS · Docker on AWS EC2 with HTTPS (Caddy) · pytest, Vitest, GitHub Actions

## Run locally

Needs Python 3.11+, uv, Node.js 22+, Docker and an OpenAI API key. Full steps: [docs/local-setup.md](docs/local-setup.md).

```powershell
Copy-Item .env.example .env
uv sync --group dev --group benchmark
npm --prefix frontend ci; npm --prefix frontend run build
docker compose up -d qdrant
uv run --env-file .env uvicorn app.main:app --reload
```
