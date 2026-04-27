# syntax=docker/dockerfile:1.7

# --- Stage 1: build ---------------------------------------------------------
# Uses the official uv image (ghcr.io/astral-sh/uv) to produce a fully hydrated
# venv with every runtime dep resolved from uv.lock. Dev deps are excluded so
# the final image stays lean.
FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim AS build

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dep layer — cached when only source changes.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

# Project layer — installs the agentic_ai wheel into the same venv.
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# --- Stage 2: runtime -------------------------------------------------------
FROM python:3.11-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN useradd --create-home --uid 1000 agentic_ai
WORKDIR /app

COPY --from=build --chown=agentic_ai:agentic_ai /app/.venv /app/.venv
COPY --chown=agentic_ai:agentic_ai src ./src
COPY --chown=agentic_ai:agentic_ai domains ./domains
COPY --chown=agentic_ai:agentic_ai pyproject.toml README.md ./

# Tell the domain-pack loader where packs live inside the image. Compose overrides
# this with a bind mount so operators can edit packs without rebuilding.
ENV DOMAINS_ROOT=/app/domains

USER agentic_ai

EXPOSE 8000

# Default: boot the FastAPI app. Override CMD for `agentic-ai seed` / `agentic-ai chat`.
CMD ["agentic-ai", "serve", "--host", "0.0.0.0", "--port", "8000"]
