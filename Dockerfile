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

# /data holds the SQLite file; a new named volume copies this owner from the image.
RUN useradd --create-home appuser && mkdir /data && chown appuser /data
USER appuser

EXPOSE 8000
# Caddy (another container) sets X-Forwarded-Proto; trusting it makes the Google
# sign-in return address https. Port 8000 is not published, so only Caddy reaches it.
CMD ["/app/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
