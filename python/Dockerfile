# Stages: base (dependencies), runner (the agent runner, with git and a non-root user), app (the default,
# for the wrapper, worker and mock apis). Build the runner with `--target runner`.
FROM python:3.12-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH"
COPY . .

# Claude Code ships as a native binary inside its npm package, so this stage only downloads it. The version is
# pinned, because the adapter reads its stream-json events and a new release can change them.
FROM node:22-bookworm-slim AS claude-code
RUN npm install -g @anthropic-ai/claude-code@2.1.301

# The harness runs inside this image, so it holds git, the Claude Code binary and pytest (the agent runs the tests
# of the repo it edits), and nothing that can reach n8n or Temporal (the compose file also keeps it off their
# network). Uid 10001 owns the jobs volume and the bare repo the mock profile pushes to. The harness process runs
# as uid 10002 when the runner is started as root with HARNESS_UID set, so it cannot read the runner's environment.
# git refuses a repository owned by another uid unless `safe.directory` comes from a config file (never from `-c`),
# and the root-owned runner meets the 10001-owned bare repo and the 10002-owned workspace, so it reads /etc/runner-gitconfig.
FROM base AS runner
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && uv pip install --python /app/.venv/bin/python pytest==9.1.1 \
    && useradd --uid 10001 --create-home runner \
    && useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin harness \
    && mkdir /jobs \
    && chown runner /jobs \
    && printf '[safe]\n\tdirectory = *\n' > /etc/runner-gitconfig
COPY --from=claude-code /usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe /usr/local/bin/claude
# The compose file starts this image as root and drops what it does not need. Without HARNESS_UID the process
# stays whoever it is started as, which is what the tests and a plain `docker run --user` want.
USER runner
ENV JOBS_DIR=/jobs
CMD ["uvicorn", "agent_runner.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8200"]

FROM base AS app
