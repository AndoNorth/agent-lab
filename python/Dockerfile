# Stages: base (dependencies), runner (the agent runner, with git and a non-root user), app (the default,
# for the wrapper, worker and mock apis). Build the runner with `--target runner`.
FROM python:3.12-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH"
COPY . .

# The harness runs inside this image, so it holds git and nothing that can reach n8n or Temporal
# (the compose file also keeps it off their network). Uid 10001 owns the jobs volume and the bare
# repo the mock profile pushes to.
FROM base AS runner
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home runner \
    && mkdir /jobs \
    && chown runner /jobs
USER runner
ENV JOBS_DIR=/jobs
CMD ["uvicorn", "agent_runner.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8200"]

FROM base AS app
