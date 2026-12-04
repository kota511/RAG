# Stage 1: build the React page. Only the built files go into the final image, not Node.js.
FROM node:26.14.0-slim AS page
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Writes to ../app/static/dist, that is /app/static/dist in this stage.
RUN npm run build

FROM python:3.12.9-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.23 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev

COPY app ./app
COPY --from=page /app/static/dist ./app/static/dist

# /data holds the SQLite file; a new named volume copies this owner from the image.
RUN useradd --create-home appuser && mkdir /data && chown appuser /data
# The re-rank model (80 MB) goes into the image, so the server never downloads it.
RUN .venv/bin/python -c "from app.rerank import cross_encoder; cross_encoder()" && chown -R appuser /app/models
# If the stored model ever fails to load, fail instead of downloading it at run time.
ENV HF_HUB_OFFLINE=1
USER appuser

EXPOSE 8000
# Caddy (another container) sets X-Forwarded-Proto; trusting it makes the Google
# sign-in return address https. Port 8000 is not published, so only Caddy reaches it.
CMD ["/app/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
