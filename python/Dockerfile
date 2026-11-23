# Stages: base (dependencies), runner (the agent runner, with git and a non-root user), jira (the JIRA tracker, with acli),
# app (the default, for the wrapper, worker and mock apis). Build the runner with `--target runner`.
# Every base image is pinned by digest, so a rebuild never picks up a new Python, uv or Node on its own. To move one,
# read the new digest with `docker buildx imagetools inspect <image:tag>`, then rebuild and run the checks.
FROM python:3.12-slim-bookworm@sha256:34386ef0cb081344d7ec1c103ba398e6e9f64e9ab3a1509accc92a4e24a07258 AS base
COPY --from=ghcr.io/astral-sh/uv:0.11@sha256:77280f2f771df71f90786c314fe1bbc1e023feac652969bbf139c280babf2eb7 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH"
COPY . .

# Claude Code ships as a native binary inside its npm package, so this stage only downloads it. The version is
# pinned, because the adapter reads its stream-json events and a new release can change them.
FROM node:22-bookworm-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392 AS claude-code
RUN npm install -g @anthropic-ai/claude-code@2.1.301

# hc (herdr-core) dispatches a session to the lab host. The tarball is pinned to the checksum of the release manifest
# (https://releases.herdr.dev/core/<version>/manifest.json), so a rebuild never picks up a new hc on its own. To move
# it, read the new manifest and replace the version and both checksums. It holds one binary, `herdr-core`, and `hc` is
# the same binary under another name.
FROM scratch AS hc-amd64
ADD --checksum=sha256:3054ec3992ce80c5715d721caa9dcefa6056721d15dc113f4750afce763ba5df https://releases.herdr.dev/core/0.1.22/herdr-core-linux-x86_64.tar.gz /hc.tar.gz
FROM scratch AS hc-arm64
ADD --checksum=sha256:98757985245d45f8d73dd85e68b139b7f167c28488bb89edd9834c3f5a5cf4cf https://releases.herdr.dev/core/0.1.22/herdr-core-linux-aarch64.tar.gz /hc.tar.gz
ARG TARGETARCH
FROM hc-${TARGETARCH} AS hc

# The harness runs inside this image, so it holds git, the Claude Code binary and pytest (the agent runs the tests
# of the repo it edits), and nothing that can reach n8n or Temporal (the compose file also keeps it off their
# network). Uid 10001 owns the jobs volume and the bare repo the mock profile pushes to. The harness process runs
# as uid 10002 when the runner is started as root with AIATM_HARNESS_UID set, so it cannot read the runner's environment.
# git refuses a repository owned by another uid unless `safe.directory` comes from a config file (never from `-c`),
# and the root-owned runner meets the 10001-owned bare repo and the 10002-owned workspace, so it reads /etc/runner-gitconfig.
FROM base AS runner
RUN apt-get update \
    && apt-get install -y --no-install-recommends git openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && uv pip install --python /app/.venv/bin/python pytest==9.1.1 \
    && useradd --uid 10001 --create-home runner \
    && useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin harness \
    && mkdir /jobs \
    && chown runner /jobs \
    && printf '[safe]\n\tdirectory = *\n' > /etc/runner-gitconfig
RUN --mount=from=hc,source=/hc.tar.gz,target=/tmp/hc.tar.gz \
    tar -xzf /tmp/hc.tar.gz -C /usr/local/bin herdr-core \
    && ln -s herdr-core /usr/local/bin/hc \
    && hc --version
COPY --from=claude-code /usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe /usr/local/bin/claude
# The compose file starts this image as root and drops what it does not need. Without AIATM_HARNESS_UID the process
# stays whoever it is started as, which is what the tests and a plain `docker run --user` want.
USER runner
ENV AIATM_JOBS_DIR=/jobs
CMD ["uvicorn", "agent_runner.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8200"]

# acli, the JIRA command line, is one static binary. Atlassian publishes no versioned download, only `latest`, so the
# checksum pins the build to the release that was read: a newer release fails the build until the pin is moved on
# purpose. To move it, download both files, read the release notes, and replace the two checksums:
#   curl -sO https://acli.atlassian.com/linux/latest/acli_linux_amd64/acli && sha256sum acli   (and acli_linux_arm64)
# The pin below holds acli 1.3.39-stable (see docs/dev-env-setup.md#the-jira-tracker-acli).
FROM scratch AS acli-amd64
ADD --chmod=755 --checksum=sha256:789895695202e8901c0dfd3725672135d44809e0a0673abc2a20ae87417df652 https://acli.atlassian.com/linux/latest/acli_linux_amd64/acli /acli
FROM scratch AS acli-arm64
ADD --chmod=755 --checksum=sha256:f6f08c462ae00f59ef52356a7bcb4e351dfd00dd180af1cfde8f808fa67ef8ac https://acli.atlassian.com/linux/latest/acli_linux_arm64/acli /acli
ARG TARGETARCH
FROM acli-${TARGETARCH} AS acli

# The JIRA tracker service: the python app and acli, with nothing else of the runner. In the mock profile acli is the
# fake of jira_tracker/bin/fake-acli, which the same image carries. Compose starts it as the host user, because the
# login it mounts read-only belongs to that user.
FROM base AS jira
COPY --from=acli /acli /usr/local/bin/acli
CMD ["uvicorn", "jira_tracker.app:from_env", "--factory", "--host", "0.0.0.0", "--port", "8300"]

FROM base AS app
