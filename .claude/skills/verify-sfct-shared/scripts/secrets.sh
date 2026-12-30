#!/usr/bin/env bash
# Keeps secret values out of output and evidence. Run as a filter, or source it for `verify_secret_values`.
#   some-command 2>&1 | secrets.sh          replaces every secret value with <redacted:NAME>
#   secrets.sh --scan <dir>...              exits 1, naming the NAME and the file (never the value), when a value is in a file
# The values come from the env files of the stack, the n8n API key file of the isolated copy, and the token and key
# names of the caller's shell. A value shorter than 8 characters is left alone: it would blank ordinary text.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

SECRET_NAMES=(SFCT_INTEGRATION_KEY N8N_ENCRYPTION_KEY N8N_API_KEY POSTGRES_PASSWORD POSTGRES_NON_ROOT_PASSWORD
	SFCT_GIT_TOKEN GITHUB_TOKEN GITLAB_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CLAUDE_CODE_OAUTH_TOKEN SFCT_JIRA_API_TOKEN)

# NAME<TAB>value lines, one per secret that is set and long enough.
verify_secret_values() {
	local file name value key_file="$SFCT_VERIFY_REPO_ROOT/stacks/.n8n-api-key$SFCT_STACK_SUFFIX"
	for name in "${SECRET_NAMES[@]}"; do
		value="${!name:-}"
		[ "${#value}" -lt 8 ] || printf '%s\t%s\n' "$name" "$value"
		for file in "${SFCT_N8N_ENV_FILE:-}" "${SFCT_AGENT_ENV_FILE:-}"; do
			value="$(_verify_env_value "$file" "$name" 2>/dev/null || true)"
			[ "${#value}" -lt 8 ] || printf '%s\t%s\n' "$name" "$value"
		done
	done
	[ ! -s "$key_file" ] || printf 'N8N_API_KEY\t%s\n' "$(cat "$key_file")"
	key_file="$SFCT_VERIFY_REPO_ROOT/stacks/.n8n-mcp-token$SFCT_STACK_SUFFIX"
	[ ! -s "$key_file" ] || printf 'N8N_MCP_TOKEN\t%s\n' "$(cat "$key_file")"
}

case "${1:-}" in
	"")
		secrets="$(mktemp)"
		trap 'rm -f "$secrets"' EXIT
		chmod 600 "$secrets"
		verify_secret_values | sort -u >"$secrets"
		# index/substr, not a regex: a value may hold any character.
		awk -v secrets="$secrets" '
			BEGIN { while ((getline line < secrets) > 0) { tab = index(line, "\t"); n++; name[n] = substr(line, 1, tab - 1); value[n] = substr(line, tab + 1) } }
			{ for (i = 1; i <= n; i++) while ((at = index($0, value[i])) > 0) $0 = substr($0, 1, at - 1) "<redacted:" name[i] ">" substr($0, at + length(value[i]))
			  print; fflush() }'
		;;
	--scan)
		shift
		secrets="$(mktemp)"
		trap 'rm -f "$secrets"' EXIT
		chmod 600 "$secrets"
		verify_secret_values | sort -u >"$secrets"
		found=0
		while IFS=$'\t' read -r name value; do
			# -a: a binary file such as a trace archive can hold a value as well.
			while IFS= read -r hit; do
				echo "secret $name found in $hit" >&2
				found=1
			done < <(grep -rlaF -- "$value" "$@" 2>/dev/null)
		done <"$secrets"
		exit "$found"
		;;
	*) echo "usage: secrets.sh | secrets.sh --scan <dir>..." >&2; exit 2 ;;
esac
