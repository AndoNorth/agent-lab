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
# as uid 10002 when the runner is started as root with SFCT_HARNESS_UID set, so it cannot read the runner's environment.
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
# The compose file starts this image as root and drops what it does not need. Without SFCT_HARNESS_UID the process
# stays whoever it is started as, which is what the tests and a plain `docker run --user` want.
USER runner
ENV SFCT_JOBS_DIR=/jobs
CMD ["uvicorn", "agent_runner.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8200"]

# acli, the JIRA command line, is one static binary. Atlassian publishes no versioned download, so the binaries are
# vendored in vendor/acli (see its README) and passed in as the `acli-vendor` build context, which stacks/ticket-agent/compose.yaml
# sets for the jira service. The build checks them against vendor/acli/SHA256SUMS. Only the jira target uses this stage.
FROM base AS acli
ARG TARGETARCH
COPY --from=acli-vendor / /tmp/acli/
RUN cd /tmp/acli && grep " acli-linux-${TARGETARCH}$" SHA256SUMS | sha256sum -c - && install -m 0755 "acli-linux-${TARGETARCH}" /acli

# The JIRA tracker service: the python app and acli, with nothing else of the runner. In the mock profile acli is the
# fake of jira_tracker/bin/fake-acli, which the same image carries. Compose starts it as the host user, because the
# login it mounts read-only belongs to that user.
FROM base AS jira
COPY --from=acli /acli /usr/local/bin/acli
CMD ["uvicorn", "jira_tracker.app:from_env", "--factory", "--host", "0.0.0.0", "--port", "8300"]

# The mock stack's stand-in for a lab dispatch host (the `dispatch` compose profile): sshd, git, hc and a fake
# `claude`, so SFCT_HARNESS=agent_runner.harness.hc_dispatch:factory can run a whole job with no account and no token.
# It is not a runner and holds no factory code: it has the factory's toolchain for the layer's preflight, and a clone of the
# repo's HEAD, from which each run's first job builds the workspace (SFCT_HC_WORKSPACE_SOURCE).
# A session with Bash runs the tests of the repo it edits, as the runner's does, so the host has the runner's pytest, and
# bubblewrap and socat, in which claude runs each of those commands apart from the run token (SCRUB in hc_dispatch.py).
FROM python:3.12-slim-bookworm@sha256:34386ef0cb081344d7ec1c103ba398e6e9f64e9ab3a1509accc92a4e24a07258 AS dispatch-host
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-server git jq procps bubblewrap socat \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --root-user-action=ignore pytest==9.1.1 \
    && useradd --uid 1000 --create-home --shell /bin/bash lab \
    && usermod -p '*' lab \
    && printf '%s\n' 'PasswordAuthentication no' 'KbdInteractiveAuthentication no' 'PermitRootLogin no' \
        'AllowUsers lab' 'PermitUserEnvironment no' 'SetEnv XDG_RUNTIME_DIR=/run/user/1000' > /etc/ssh/sshd_config_dispatch
RUN --mount=from=hc,source=/hc.tar.gz,target=/tmp/hc.tar.gz \
    tar -xzf /tmp/hc.tar.gz -C /usr/local/bin herdr-core \
    && ln -s herdr-core /usr/local/bin/hc \
    && hc --version
# The agent-lab layer's platform preflight checks the factory's toolchain, which a lab host has as well: uv, node with vp, and
# the docker CLI. Each comes from the same pinned image the other stages use, or at a pinned version, so the stand-in passes it.
COPY --from=ghcr.io/astral-sh/uv:0.11@sha256:77280f2f771df71f90786c314fe1bbc1e023feac652969bbf139c280babf2eb7 /uv /usr/local/bin/uv
COPY --from=node:22-bookworm-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392 /usr/local/bin/node /usr/local/bin/node
COPY --from=node:22-bookworm-slim@sha256:c3de60bf2f9dd0ac6370e6117950ff62d6e339527e7472301c9c78a017978392 /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && npm install -g vite-plus@1.2.0 \
    && npm cache clean --force
COPY --from=docker:27-cli@sha256:851f91d241214e7c6db86513b270d58776379aacc5eb9c4a87e5b47115e3065c /usr/local/bin/docker /usr/local/bin/docker
COPY dispatch_host/fake-claude /usr/local/bin/claude
COPY dispatch_host/entrypoint.sh /usr/local/bin/dispatch-entrypoint
ENV XDG_RUNTIME_DIR=/run/user/1000 SFCT_DISPATCH_WORKSPACE=/home/lab/workspace SFCT_DISPATCH_SOURCE=/home/lab/agent-lab
EXPOSE 22
ENTRYPOINT ["/usr/local/bin/dispatch-entrypoint"]

# The same stand-in with the runner's own Claude Code in place of the fake (SFCT_DISPATCH_CLAUDE=real in scripts/stack.sh):
# the binary comes from the claude-code stage the runner copies, so both run one pinned version. A session on it is a real
# Claude Code session, which needs a person's own token and reaches Anthropic over the stand-in's ordinary outbound network.
FROM dispatch-host AS dispatch-host-real
COPY --from=claude-code /usr/local/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe /usr/local/bin/claude

FROM base AS app
# Only the wrapper and worker report the version. It sits here, not in base, so a new commit's version does not
# rebuild the runner stage's layers. An image has no .git: scripts/stack.sh passes it as a build argument.
ARG SFCT_ENGINE_VERSION=
ENV SFCT_ENGINE_VERSION=${SFCT_ENGINE_VERSION}
