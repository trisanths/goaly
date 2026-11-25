FROM python:3.12-slim

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.11.6 /uv /bin/uv

# Dependencies first, so code edits don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY web ./web
COPY redteam ./redteam
COPY server.py cli.py ./

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# Pass the model token at run time: docker run -e ANTHROPIC_API_KEY=... (or paste it in the UI).
CMD ["uv", "run", "--no-sync", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
