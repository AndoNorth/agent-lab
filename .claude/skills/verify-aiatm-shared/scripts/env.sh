# shellcheck shell=bash
# Sourced by every script in this skill. Every default can be overridden from the caller's environment.
#
# One checkout gets one isolated copy of the stacks: a compose suffix, a block of ten ports and a state directory, all
# derived from the checkout's path, so two worktrees never share a project, a port or a volume, and none of them is the
# stack on the default ports that a person may be using.

AIATM_VERIFY_SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AIATM_VERIFY_SKILLS_ROOT="$(dirname "$AIATM_VERIFY_SKILL_DIR")"
AIATM_VERIFY_REPO_ROOT="$(git -C "$AIATM_VERIFY_SKILL_DIR" rev-parse --show-toplevel)"

# Gitignored. cleanup.sh never touches the evidence, only what this skill started.
AIATM_VERIFY_EVIDENCE_DIR="${AIATM_VERIFY_EVIDENCE_DIR:-$AIATM_VERIFY_REPO_ROOT/.verify-evidence}"
AIATM_VERIFY_STACK_DIR="$AIATM_VERIFY_EVIDENCE_DIR/stack"

_verify_hash="$(printf %s "$AIATM_VERIFY_REPO_ROOT" | sha1sum | cut -c1-8)"
# The compose suffix: project names, networks and the stack-state file carry it (see the header of scripts/stack.sh).
AIATM_VERIFY_ID="${AIATM_VERIFY_ID:-v${_verify_hash:0:6}}"
# Ten ports from the base: n8n, temporal, temporal ui, wrapper, mock-apis, local-backend, gateway, web app, jira-tracker.
# 20000-31990 stays below the range the kernel hands out to outgoing connections.
AIATM_VERIFY_PORT_BASE="${AIATM_VERIFY_PORT_BASE:-$((20000 + 16#$_verify_hash % 1200 * 10))}"
unset _verify_hash

# The profile the stack runs: mock needs no network, no GPU and no token. live is only for the sandbox domain.
AIATM_VERIFY_PROFILE="${AIATM_VERIFY_PROFILE:-mock}"

export AIATM_STACK_SUFFIX="-$AIATM_VERIFY_ID"
export AIATM_N8N_HOST_PORT="$AIATM_VERIFY_PORT_BASE"
export AIATM_TEMPORAL_PORT=$((AIATM_VERIFY_PORT_BASE + 1))
export AIATM_TEMPORAL_UI_PORT=$((AIATM_VERIFY_PORT_BASE + 2))
export AIATM_WRAPPER_PORT=$((AIATM_VERIFY_PORT_BASE + 3))
export AIATM_MOCK_APIS_PORT=$((AIATM_VERIFY_PORT_BASE + 4))
export AIATM_LOCAL_BACKEND_PORT=$((AIATM_VERIFY_PORT_BASE + 5))
export AIATM_GATEWAY_PORT=$((AIATM_VERIFY_PORT_BASE + 6))
AIATM_VERIFY_WEB_PORT=$((AIATM_VERIFY_PORT_BASE + 7))
export AIATM_JIRA_TRACKER_PORT=$((AIATM_VERIFY_PORT_BASE + 8))
export AIATM_N8N_URL="http://localhost:$AIATM_N8N_HOST_PORT"
export AIATM_MOCK_ADMIN_DIRECT_URL="http://localhost:$AIATM_MOCK_APIS_PORT/_admin"
export AIATM_GATEWAY_DIRECT_URL="http://localhost:$AIATM_GATEWAY_PORT"
AIATM_VERIFY_WEB_URL="${AIATM_VERIFY_WEB_URL:-http://localhost:$AIATM_VERIFY_WEB_PORT}"

# The check scripts start more runs an hour than the default run-start cap allows (docs/ci.md).
export AIATM_RATE_CAP_PER_HOUR="${AIATM_RATE_CAP_PER_HOUR:-50}"

# The mock profile runs on env files this skill makes, with fresh random keys, so it needs nothing from the owner's
# checkout and never reads a real token. The live profile has no stand-in: it needs the owner's own env files.
if [ "$AIATM_VERIFY_PROFILE" = mock ]; then
	export AIATM_N8N_ENV_FILE="${AIATM_N8N_ENV_FILE:-$AIATM_VERIFY_STACK_DIR/n8n.env}"
	export AIATM_AGENT_ENV_FILE="${AIATM_AGENT_ENV_FILE:-$AIATM_VERIFY_STACK_DIR/agent.env}"
fi
# shellcheck source=../../verify-aiatm-sandbox/live-env.sh
[ "$AIATM_VERIFY_PROFILE" != live ] || . "$AIATM_VERIFY_SKILLS_ROOT/verify-aiatm-sandbox/live-env.sh"
# The file tracker's ticket file lives with the evidence, so the stack never edits the one under stacks/ticket-agent/data.
export AIATM_TRACKER_FILE="${AIATM_TRACKER_FILE:-$AIATM_VERIFY_STACK_DIR/tickets/tickets.yaml}"

# stack.sh refuses to start while an old name is set in the shell, so the check scripts need the new one only.
_verify_env_value() { # <file> <NAME>
	[ -f "$1" ] || return 0
	{ grep -E "^$2=" "$1" || true; } | tail -n1 | cut -d= -f2-
}
if [ -z "${AIATM_INTEGRATION_KEY:-}" ] && [ -n "${AIATM_N8N_ENV_FILE:-}" ]; then
	AIATM_INTEGRATION_KEY="$(_verify_env_value "$AIATM_N8N_ENV_FILE" AIATM_INTEGRATION_KEY)"
	export AIATM_INTEGRATION_KEY
fi

# One browser binary for Playwright and chrome-devtools-axi: the newest Chromium Playwright installed, else the one named.
if [ -z "${AIATM_VERIFY_CHROME:-}" ]; then
	AIATM_VERIFY_CHROME="$(ls -d "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | sort -V | tail -1)"
fi
# Two ways to get a browser for chrome-devtools-axi. Launch (the default) starts a private Chrome with an explicit binary
# and --no-sandbox, because the default bridge does not start under WSL, one session per checkout so parallel runs stay
# apart. Attach (AIATM_VERIFY_CDP_URL=http://host:port) drives a browser that is already running and exposes the Chrome
# DevTools protocol, such as a real Windows browser from WSL, or the browser that can reach a UI on another machine.
# Playwright always launches its own Chromium, so attach mode is for the axi driver.
export CHROME_DEVTOOLS_AXI_SESSION="${CHROME_DEVTOOLS_AXI_SESSION:-verify-aiatm-$AIATM_VERIFY_ID}"
if [ -n "${AIATM_VERIFY_CDP_URL:-}" ]; then
	AIATM_VERIFY_BROWSER=attach
	export CHROME_DEVTOOLS_AXI_BROWSER_URL="$AIATM_VERIFY_CDP_URL"
	unset CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH CHROME_DEVTOOLS_AXI_CHROME_ARGS
else
	AIATM_VERIFY_BROWSER=launch
	unset CHROME_DEVTOOLS_AXI_BROWSER_URL
	export CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH="${CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH:-$AIATM_VERIFY_CHROME}"
	export CHROME_DEVTOOLS_AXI_CHROME_ARGS="${CHROME_DEVTOOLS_AXI_CHROME_ARGS:---no-sandbox}"
fi

AIATM_VERIFY_OWNED_FILE="$AIATM_VERIFY_STACK_DIR/owned.env"
AIATM_VERIFY_WEB_PIDFILE="$AIATM_VERIFY_STACK_DIR/web-$AIATM_VERIFY_WEB_PORT.pid"
AIATM_VERIFY_WEB_LOG="$AIATM_VERIFY_STACK_DIR/web-$AIATM_VERIFY_WEB_PORT.log"

# The compose projects stack.sh names with the suffix.
verify_projects() { echo "temporal$AIATM_STACK_SUFFIX n8n-compose$AIATM_STACK_SUFFIX ticket-agent$AIATM_STACK_SUFFIX"; }

# The n8n API key file stack.sh keeps for this suffix. It is only valid for the n8n volume it was made against.
verify_n8n_key_file() { echo "$AIATM_VERIFY_REPO_ROOT/stacks/.n8n-api-key$AIATM_STACK_SUFFIX"; }

# True when the n8n compose project of this suffix has a volume (its database holds the API key's owner).
verify_n8n_volume_exists() {
	[ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=n8n-compose$AIATM_STACK_SUFFIX" 2>/dev/null)" ]
}

# Every port of the block, as "name port".
verify_ports() {
	printf '%s\n' "n8n $AIATM_N8N_HOST_PORT" "temporal $AIATM_TEMPORAL_PORT" "temporal-ui $AIATM_TEMPORAL_UI_PORT" \
		"wrapper $AIATM_WRAPPER_PORT" "mock-apis $AIATM_MOCK_APIS_PORT" "local-backend $AIATM_LOCAL_BACKEND_PORT" \
		"gateway $AIATM_GATEWAY_PORT" "web $AIATM_VERIFY_WEB_PORT" "jira-tracker $AIATM_JIRA_TRACKER_PORT"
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
	[ -f "$AIATM_VERIFY_OWNED_FILE" ] || return 1
	[ "$(_verify_env_value "$AIATM_VERIFY_OWNED_FILE" id)" = "$AIATM_VERIFY_ID" ] \
		&& [ "$(_verify_env_value "$AIATM_VERIFY_OWNED_FILE" repo)" = "$AIATM_VERIFY_REPO_ROOT" ]
}

# The tracker and code host the recorded stack runs, as "tracker/codehost", or nothing.
verify_stack_backends() {
	verify_stack_is_ours || return 0
	echo "$(_verify_env_value "$AIATM_VERIFY_OWNED_FILE" tracker)/$(_verify_env_value "$AIATM_VERIFY_OWNED_FILE" codehost)"
}

# True when the recorded stack runs the service that answers the file tracker or the local code host.
verify_uses_local_backend() {
	local backends
	backends="$(verify_stack_backends)"
	[ "${backends%/*}" = file ] || [ "${backends#*/}" = local ]
}

# True when the recorded stack reads tickets from JIRA through acli (the fake acli, in the mock profile).
verify_uses_jira() { [ "$(verify_stack_backends | cut -d/ -f1)" = jira ]; }
