#!/usr/bin/env bash
# Read-only: can a live pass on the sandbox repo run from this checkout? It answers before anything is started or written.
# Usage: doctor.sh [--allow-reset] [--rehearse]
#   --allow-reset  the sandbox may hold leftover agent state (open agent/* pull requests, tickets not agent:ready) and
#                  the pass may reset it. Without it, leftovers make the doctor fail: they may belong to someone else's pass.
#   --rehearse     check the mock rehearsal instead: the scripts against the mock service of the isolated stack
# It prints the name of a variable, never its value, and never writes to GitHub: the reset it reads is `--dry-run`.
set -uo pipefail
here="$(dirname "${BASH_SOURCE[0]}")"
allow_reset=0 rehearse=0
for arg in "$@"; do
	case "$arg" in
		--allow-reset) allow_reset=1 ;;
		--rehearse) rehearse=1 ;;
		*) echo "doctor: unknown flag $arg" >&2; exit 2 ;;
	esac
done
# The live profile reads the owner's own env files, the rehearsal runs on the isolated mock stack.
if [ "$rehearse" = 1 ]; then AIATM_VERIFY_PROFILE=mock; else AIATM_VERIFY_PROFILE=live; fi
export AIATM_VERIFY_PROFILE
source "$here/../verify-aiatm-shared/scripts/env.sh"
source "$here/live-env.sh"

failed=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; failed=1; }
info() { echo "info  $*"; }

if [ "$rehearse" = 1 ]; then
	"$AIATM_VERIFY_SKILL_DIR/scripts/doctor.sh" || failed=1
	[ "$failed" = 0 ] && echo "doctor: the rehearsal is worth driving" || echo "doctor: the rehearsal is NOT worth driving, fix the FAIL lines first"
	exit "$failed"
fi

for tool in docker jq curl git; do command -v "$tool" >/dev/null && ok "$tool on PATH" || bad "$tool is not on PATH"; done
docker info >/dev/null 2>&1 && ok "the docker daemon answers" || bad "the docker daemon does not answer"

# The env files, by name.
[ -n "$AIATM_N8N_ENV_FILE" ] && ok "n8n env file found" || bad "no stacks/n8n/.env in this checkout or the main checkout (copy stacks/n8n/.env.example, docs/dev-env-setup.md)"
[ -n "$AIATM_AGENT_ENV_FILE" ] && ok "agent env file found" || bad "no stacks/ticket-agent/.env in this checkout or the main checkout (copy stacks/ticket-agent/.env.example)"
if [ -n "$AIATM_N8N_ENV_FILE" ] && [ -n "$AIATM_AGENT_ENV_FILE" ]; then
	for pair in "$AIATM_N8N_ENV_FILE:AIATM_INTEGRATION_KEY" "$AIATM_N8N_ENV_FILE:N8N_ENCRYPTION_KEY" "$AIATM_AGENT_ENV_FILE:AIATM_INTEGRATION_KEY"; do
		[ -n "$(_verify_env_value "${pair%%:*}" "${pair#*:}")" ] && ok "${pair#*:} is set in $(basename "$(dirname "${pair%%:*}")")/.env" || bad "${pair#*:} is not set in ${pair%%:*}"
	done
	[ "$(_verify_env_value "$AIATM_N8N_ENV_FILE" AIATM_INTEGRATION_KEY)" = "$(_verify_env_value "$AIATM_AGENT_ENV_FILE" AIATM_INTEGRATION_KEY)" ] \
		&& ok "AIATM_INTEGRATION_KEY matches in both env files" || bad "AIATM_INTEGRATION_KEY differs between the two env files"
	if [ -n "${AIATM_GIT_TOKEN:-}" ] || [ -n "$(_verify_env_value "$AIATM_AGENT_ENV_FILE" AIATM_GIT_TOKEN)" ]; then ok "AIATM_GIT_TOKEN is set"; else bad "AIATM_GIT_TOKEN is not set: the sandbox token goes in stacks/ticket-agent/.env"; fi
	# A name from before the AIATM_ prefix makes stack.sh refuse, and it is better to hear that here.
	stale="$(bash -c 'source "$1/scripts/lib/env-names.sh"; reject_old_env_names "$2" "$3"' _ "$AIATM_VERIFY_REPO_ROOT" "$AIATM_N8N_ENV_FILE" "$AIATM_AGENT_ENV_FILE" 2>&1)"
	[ -z "$stale" ] && ok "no env name from before the AIATM_ prefix" || { bad "an old env name is set:"; echo "$stale" | sed 's/^/        /'; }
fi

# The product agent never runs on a Claude subscription.
[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && ok "CLAUDE_CODE_OAUTH_TOKEN is not set" || bad "CLAUDE_CODE_OAUTH_TOKEN is set in this shell: stack.sh refuses to start with it"
model="${AIATM_MODEL_IMPLEMENT:-$(_verify_env_value "$AIATM_VERIFY_REPO_ROOT/stacks/ticket-agent/live.env" AIATM_MODEL_IMPLEMENT)}"
info "implement model $model"
case "$model" in
	anthropic/*)
		{ [ -n "${ANTHROPIC_API_KEY:-}" ] || [ -n "$(_verify_env_value "${AIATM_AGENT_ENV_FILE:-/dev/null}" ANTHROPIC_API_KEY)" ]; } \
			&& ok "ANTHROPIC_API_KEY is set for an anthropic/ model" || bad "$model needs ANTHROPIC_API_KEY, which is not set" ;;
	ollama/*)
		if command -v ollama >/dev/null; then
			ok "ollama on PATH"
			ollama list 2>/dev/null | awk 'NR > 1 {print $1}' | grep -qx "${model#ollama/}" && ok "the model ${model#ollama/} is pulled" || bad "ollama does not hold ${model#ollama/}: ollama pull ${model#ollama/}"
		else
			bad "ollama is not on PATH, and $model runs on it"
		fi
		command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1 && ok "a GPU is present" || bad "no GPU (nvidia-smi): a live pass with a local model needs one" ;;
	*) bad "no implement model is set (AIATM_MODEL_IMPLEMENT in stacks/ticket-agent/live.env)" ;;
esac

# Isolation: the copy of this checkout must be absent, or started by this skill.
if verify_stack_is_ours; then
	ok "the stack of $AIATM_STACK_SUFFIX was started by this skill"
elif verify_projects_exist; then
	bad "containers of $(verify_projects | tr ' ' ',') exist, but this skill did not start them: do not drive them. Pick another AIATM_VERIFY_ID"
else
	while read -r name port; do
		verify_port_busy "$port" && bad "port $port ($name) is in use by pid $(verify_port_owner "$port"): set AIATM_VERIFY_PORT_BASE to another block" || true
	done < <(verify_ports)
	ok "no stack of $AIATM_STACK_SUFFIX yet, and its ports are free"
fi
if (ss -ltnH "sport = :11500" | grep -q .); then info "the private Ollama port 11500 is in use: live-pass.sh needs it free, or --host-ollama"; fi

# The sandbox repo, read with the token and nothing else. sandbox.sh passes the token to curl on stdin.
repo_json="$(cd "$AIATM_VERIFY_REPO_ROOT" && bash -c 'source scripts/lib/sandbox.sh && gh GET "" && echo "$STATUS" && echo "$BODY"' 2>&1)"
status="$(sed -n 1p <<<"$repo_json")"
if [ "$status" = 200 ]; then
	body="$(sed -n '2,$p' <<<"$repo_json")"
	ok "the sandbox repo $(jq -r .full_name <<<"$body") is readable with the token (default branch $(jq -r .default_branch <<<"$body"))"
	[ "$(jq -r '.permissions.push // "unknown"' <<<"$body")" = true ] && ok "the token can push to it" || bad "the token cannot push to the sandbox repo (Issues, Pull requests and Contents, all read and write)"
	plan="$(cd "$AIATM_VERIFY_REPO_ROOT" && ./scripts/reset-sandbox.sh --dry-run 2>&1)"
	changes="$(sed -n 's/^dry run: \([0-9]*\) change.*/\1/p' <<<"$plan")"
	if [ -z "$changes" ] && grep -q 'already clean' <<<"$plan"; then
		ok "the sandbox is clean: a reset would change nothing"
	elif [ "$allow_reset" = 1 ]; then
		ok "the sandbox holds ${changes:-?} leftover change(s) and --allow-reset says the pass may reset them"
	else
		bad "the sandbox is not clean: a reset would make ${changes:-an unknown number of} change(s), and they may belong to someone else's pass. Look at ./scripts/reset-sandbox.sh --dry-run, then pass --allow-reset"
	fi
else
	bad "reading the sandbox repo failed: $(tail -n +1 <<<"$repo_json" | head -3 | tr '\n' ' ')"
fi

if [ "$failed" = 0 ]; then echo "doctor: a live pass is worth running"; else echo "doctor: a live pass is NOT worth running, fix the FAIL lines first"; fi
exit "$failed"
