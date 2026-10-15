# SkyRec: Streamlit ops UI. Replay mode works with no secrets; set GEMINI_API_KEY to enable Live mode.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PORT=8501
COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /usr/local/bin/uv
WORKDIR /app

# Dependencies first (cached layer), then the project.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev \
 && uv run python -m scripts.seed

EXPOSE 8501
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:${PORT}/_stcore/health')"
CMD ["sh", "-c", "uv run --no-sync streamlit run app/streamlit_app.py --server.port ${PORT} --server.address 0.0.0.0"]
