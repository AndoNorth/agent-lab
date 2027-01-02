# shellcheck shell=bash
# Sourced by every script in this skill. Every default can be overridden from the caller's environment.
#
# One checkout gets one isolated copy of the stacks: a compose suffix, a block of ten ports and a state directory, all
# derived from the checkout's path, so two worktrees never share a project, a port or a volume, and none of them is the
# stack on the default ports that a person may be using.

SFCT_VERIFY_SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SFCT_VERIFY_SKILLS_ROOT="$(dirname "$SFCT_VERIFY_SKILL_DIR")"
SFCT_VERIFY_REPO_ROOT="$(git -C "$SFCT_VERIFY_SKILL_DIR" rev-parse --show-toplevel)"

# Gitignored. cleanup.sh never touches the evidence, only what this skill started.
SFCT_VERIFY_EVIDENCE_DIR="${SFCT_VERIFY_EVIDENCE_DIR:-$SFCT_VERIFY_REPO_ROOT/.verify-evidence}"
SFCT_VERIFY_STACK_DIR="$SFCT_VERIFY_EVIDENCE_DIR/stack"

_verify_hash="$(printf %s "$SFCT_VERIFY_REPO_ROOT" | sha1sum | cut -c1-8)"
# The compose suffix: project names, networks and the stack-state file carry it (see the header of scripts/stack.sh).
SFCT_VERIFY_ID="${SFCT_VERIFY_ID:-v${_verify_hash:0:6}}"
# Ten ports from the base: n8n, temporal, temporal ui, wrapper, mock-apis, local-backend, gateway, web app, jira-tracker.
# 20000-31990 stays below the range the kernel hands out to outgoing connections.
SFCT_VERIFY_PORT_BASE="${SFCT_VERIFY_PORT_BASE:-$((20000 + 16#$_verify_hash % 1200 * 10))}"
unset _verify_hash

# The profile the stack runs: mock needs no network, no GPU and no token. live is only for the sandbox domain.
SFCT_VERIFY_PROFILE="${SFCT_VERIFY_PROFILE:-mock}"

export SFCT_STACK_SUFFIX="-$SFCT_VERIFY_ID"
export SFCT_N8N_HOST_PORT="$SFCT_VERIFY_PORT_BASE"
export SFCT_TEMPORAL_PORT=$((SFCT_VERIFY_PORT_BASE + 1))
export SFCT_TEMPORAL_UI_PORT=$((SFCT_VERIFY_PORT_BASE + 2))
export SFCT_WRAPPER_PORT=$((SFCT_VERIFY_PORT_BASE + 3))
export SFCT_MOCK_APIS_PORT=$((SFCT_VERIFY_PORT_BASE + 4))
export SFCT_LOCAL_BACKEND_PORT=$((SFCT_VERIFY_PORT_BASE + 5))
export SFCT_GATEWAY_PORT=$((SFCT_VERIFY_PORT_BASE + 6))
SFCT_VERIFY_WEB_PORT=$((SFCT_VERIFY_PORT_BASE + 7))
export SFCT_JIRA_TRACKER_PORT=$((SFCT_VERIFY_PORT_BASE + 8))
export SFCT_N8N_URL="http://localhost:$SFCT_N8N_HOST_PORT"
export SFCT_MOCK_ADMIN_DIRECT_URL="http://localhost:$SFCT_MOCK_APIS_PORT/_admin"
export SFCT_GATEWAY_DIRECT_URL="http://localhost:$SFCT_GATEWAY_PORT"
SFCT_VERIFY_WEB_URL="${SFCT_VERIFY_WEB_URL:-http://localhost:$SFCT_VERIFY_WEB_PORT}"

# The check scripts start more runs an hour than the default run-start cap allows (docs/guides/ci.md).
export SFCT_RATE_CAP_PER_HOUR="${SFCT_RATE_CAP_PER_HOUR:-50}"
# The mock stack has no Docker in the runner, so the engine draws figures with the plain stand-in exporter.
export SFCT_DRAWIO_EXPORT="${SFCT_DRAWIO_EXPORT:-fake}"

# The mock profile runs on env files this skill makes, with fresh random keys, so it needs nothing from the owner's
# checkout and never reads a real token. The live profile has no stand-in: it needs the owner's own env files.
if [ "$SFCT_VERIFY_PROFILE" = mock ]; then
	export SFCT_N8N_ENV_FILE="${SFCT_N8N_ENV_FILE:-$SFCT_VERIFY_STACK_DIR/n8n.env}"
	export SFCT_AGENT_ENV_FILE="${SFCT_AGENT_ENV_FILE:-$SFCT_VERIFY_STACK_DIR/agent.env}"
fi
# shellcheck source=../../verify-sfct-sandbox/live-env.sh
[ "$SFCT_VERIFY_PROFILE" != live ] || . "$SFCT_VERIFY_SKILLS_ROOT/verify-sfct-sandbox/live-env.sh"
# The file tracker's ticket file lives with the evidence, so the stack never edits the one under stacks/ticket-agent/data.
export SFCT_TRACKER_FILE="${SFCT_TRACKER_FILE:-$SFCT_VERIFY_STACK_DIR/tickets/tickets.yaml}"

# stack.sh refuses to start while an old name is set in the shell, so the check scripts need the new one only.
_verify_env_value() { # <file> <NAME>
	[ -f "$1" ] || return 0
	{ grep -E "^$2=" "$1" || true; } | tail -n1 | cut -d= -f2-
}
# On a first launch the env file does not exist yet when this is sourced: launch.sh makes it, so run.sh calls this
# again after prepare.sh, or the drivers inherit no key.
verify_load_key() {
	if [ -z "${SFCT_INTEGRATION_KEY:-}" ] && [ -n "${SFCT_N8N_ENV_FILE:-}" ]; then
		SFCT_INTEGRATION_KEY="$(_verify_env_value "$SFCT_N8N_ENV_FILE" SFCT_INTEGRATION_KEY)"
		export SFCT_INTEGRATION_KEY
	fi
}
verify_load_key

# One browser binary for Playwright and chrome-devtools-axi: the newest Chromium Playwright installed, else the one named.
if [ -z "${SFCT_VERIFY_CHROME:-}" ]; then
	SFCT_VERIFY_CHROME="$(ls -d "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | sort -V | tail -1 || true)"
fi
# Two ways to get a browser for chrome-devtools-axi. Launch (the default) starts a private Chrome with an explicit binary
# and --no-sandbox, because the default bridge does not start under WSL, one session per checkout so parallel runs stay
# apart. Attach (SFCT_VERIFY_CDP_URL=http://host:port) drives a browser that is already running and exposes the Chrome
# DevTools protocol, such as a real Windows browser from WSL, or the browser that can reach a UI on another machine.
# Playwright always launches its own Chromium, so attach mode is for the axi driver.
export CHROME_DEVTOOLS_AXI_SESSION="${CHROME_DEVTOOLS_AXI_SESSION:-verify-sfct-$SFCT_VERIFY_ID}"
if [ -n "${SFCT_VERIFY_CDP_URL:-}" ]; then
	SFCT_VERIFY_BROWSER=attach
	export CHROME_DEVTOOLS_AXI_BROWSER_URL="$SFCT_VERIFY_CDP_URL"
	unset CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH CHROME_DEVTOOLS_AXI_CHROME_ARGS
else
	SFCT_VERIFY_BROWSER=launch
	unset CHROME_DEVTOOLS_AXI_BROWSER_URL
	export CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH="${CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH:-$SFCT_VERIFY_CHROME}"
	export CHROME_DEVTOOLS_AXI_CHROME_ARGS="${CHROME_DEVTOOLS_AXI_CHROME_ARGS:---no-sandbox}"
fi

SFCT_VERIFY_OWNED_FILE="$SFCT_VERIFY_STACK_DIR/owned.env"
# The runner's key for the stand-in dispatch host (launch.sh --dispatch).
SFCT_VERIFY_DISPATCH_KEY="$SFCT_VERIFY_STACK_DIR/dispatch/id"
SFCT_VERIFY_WEB_PIDFILE="$SFCT_VERIFY_STACK_DIR/web-$SFCT_VERIFY_WEB_PORT.pid"
SFCT_VERIFY_WEB_LOG="$SFCT_VERIFY_STACK_DIR/web-$SFCT_VERIFY_WEB_PORT.log"

# The compose projects stack.sh names with the suffix.
verify_projects() { echo "temporal$SFCT_STACK_SUFFIX n8n-compose$SFCT_STACK_SUFFIX ticket-agent$SFCT_STACK_SUFFIX"; }

# The n8n API key file stack.sh keeps for this suffix. It is only valid for the n8n volume it was made against.
verify_n8n_key_file() { echo "$SFCT_VERIFY_REPO_ROOT/stacks/.n8n-api-key$SFCT_STACK_SUFFIX"; }

# The instance-level MCP token bootstrap-n8n-owner.sh saved beside it.
verify_n8n_mcp_token_file() { echo "$SFCT_VERIFY_REPO_ROOT/stacks/.n8n-mcp-token$SFCT_STACK_SUFFIX"; }

# True when the n8n compose project of this suffix has a volume (its database holds the API key's owner).
verify_n8n_volume_exists() {
	[ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=n8n-compose$SFCT_STACK_SUFFIX" 2>/dev/null)" ]
}

# Every port of the block, as "name port".
verify_ports() {
	printf '%s\n' "n8n $SFCT_N8N_HOST_PORT" "temporal $SFCT_TEMPORAL_PORT" "temporal-ui $SFCT_TEMPORAL_UI_PORT" \
		"wrapper $SFCT_WRAPPER_PORT" "mock-apis $SFCT_MOCK_APIS_PORT" "local-backend $SFCT_LOCAL_BACKEND_PORT" \
		"gateway $SFCT_GATEWAY_PORT" "web $SFCT_VERIFY_WEB_PORT" "jira-tracker $SFCT_JIRA_TRACKER_PORT"
}

# Prints the pid listening on a port, or nothing.
verify_port_owner() { ss -ltnpH "sport = :$1" 2>/dev/null | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -1; }

# True when something listens on the port.
verify_port_busy() { [ -n "$(ss -ltnH "sport = :$1" 2>/dev/null)" ]; }

# Host ports that containers of this checkout's compose projects publish, one per line.
verify_own_published_ports() {
	local project
	for project in $(verify_projects); do
		docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Ports}}' 2>/dev/null \
			| tr ',' '\n' | sed -n 's/.*:\([0-9]*\)->.*/\1/p'
	done | sort -u
}

# True when a container of any of this checkout's compose projects exists, running or not.
verify_projects_exist() {
	local project
	for project in $(verify_projects); do
		[ -z "$(docker ps -aq --filter "label=com.docker.compose.project=$project" 2>/dev/null)" ] || return 0
	done
	return 1
}

# True when this skill recorded that it started the stack of this checkout.
verify_stack_is_ours() {
	[ -f "$SFCT_VERIFY_OWNED_FILE" ] || return 1
	[ "$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" id)" = "$SFCT_VERIFY_ID" ] \
		&& [ "$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" repo)" = "$SFCT_VERIFY_REPO_ROOT" ]
}

# The tracker and code host the recorded stack runs, as "tracker/codehost", or nothing.
verify_stack_backends() {
	verify_stack_is_ours || return 0
	echo "$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" tracker)/$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" codehost)"
}

# True when the recorded stack runs the service that answers the file tracker or the local code host.
verify_uses_local_backend() {
	local backends
	backends="$(verify_stack_backends)"
	[ "${backends%/*}" = file ] || [ "${backends#*/}" = local ]
}

# True when the recorded stack reads tickets from JIRA through acli (the fake acli, in the mock profile).
verify_uses_jira() { [ "$(verify_stack_backends | cut -d/ -f1)" = jira ]; }

# 1 when the recorded stack runs with the stand-in dispatch host (launch.sh --dispatch), else 0.
verify_stack_dispatch() {
	verify_stack_is_ours || return 0
	[ "$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" dispatch)" = 1 ] && echo 1 || echo 0
}

# real when the recorded stack's stand-in runs the runner image's claude (launch.sh --dispatch --real-claude), else fake.
# A record from before the flag existed has no claude line, and its stand-in ran the fake.
verify_stack_claude() {
	[ "$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" claude)" = real ] && verify_stack_is_ours && echo real || echo fake
}

# The name of this copy's dispatch host container, running or not, or nothing.
verify_dispatch_container() {
	docker ps -a --filter "label=com.docker.compose.project=ticket-agent$SFCT_STACK_SUFFIX" --filter "label=com.docker.compose.service=dispatch-host" --format '{{.Names}}' 2>/dev/null | head -1
}

# The name of this copy's agent-runner container, or nothing.
verify_runner_container() {
	docker ps --filter "label=com.docker.compose.project=ticket-agent$SFCT_STACK_SUFFIX" --filter "label=com.docker.compose.service=agent-runner" --format '{{.Names}}' 2>/dev/null | head -1
}
