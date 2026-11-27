#!/usr/bin/env bash
# check-env-names.sh
#
# Fails when a variable this repository introduced is not prefixed SFCT_, so a name in a compose file, script or .env
# is either ours (SFCT_*) or an external tool's, which keeps the tool's own name. Needs no stack. Four checks:
#   1. No tracked file still uses a name from OLD_ENV_NAMES (scripts/lib/env-names.sh), the names before the rename.
#   2. Every name that an env file, a compose file, a Python os.environ read, an n8n `$env.` expression or the web
#      dev server reads is SFCT_* or one of the external names below.
#   3. No tracked file uses a stale name from STALE_ENV_NAMES, a tool's name that the first pass wrongly prefixed.
#   4. Only scripts/lib/env-names.sh and the deploy script assign GITHUB_TOKEN or GITLAB_TOKEN, from SFCT_GIT_TOKEN.
#
# A new external name goes in EXTERNAL with a comment on the tool that reads it, and anything else gets the prefix.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
source scripts/lib/env-names.sh

# Names an external tool reads or sets: Anthropic and Claude Code, the Ollama server, the postgres image, n8n itself,
# Temporal's SDK, docker compose, git, the process environment, the n8n-hosting compose settings (DOMAIN_NAME,
# SUBDOMAIN, SSL_EMAIL), the postgres setup of the n8n image's init script, and GitHub's API URL (also set by Actions).
# GITHUB_TOKEN and GITLAB_TOKEN are tool names too, but only check 4's two files may set them.
EXTERNAL='^(ANTHROPIC_|CLAUDE_|OLLAMA_|POSTGRES_(USER|PASSWORD|DB)$|N8N_(API_KEY|MCP_TOKEN|ENCRYPTION_KEY|ENFORCE_SETTINGS_FILE_PERMISSIONS|HOST|PORT|PROTOCOL|RUNNERS_ENABLED|BLOCK_ENV_ACCESS_IN_NODE)$|DB_|NODES_EXCLUDE$|NODE_ENV$|TZ$|GENERIC_TIMEZONE$|WEBHOOK_URL$|COMPOSE_|TEMPORAL_ADDRESS$|PATH$|HOME$|LANG$|GIT_(ASKPASS|TERMINAL_PROMPT|CONFIG_)|UV_|XDG_|GITHUB_API_URL$|GITLAB_(URL|PROJECTS?)$|DOMAIN_NAME$|SUBDOMAIN$|SSL_EMAIL$|POSTGRES_NON_ROOT_(USER|PASSWORD)$)'
# Names that keep their old spelling because a tool reads them in a few documented places.
DUAL_USE='OLLAMA OLLAMA_HOST OLLAMA_CONTEXT_LENGTH PROFILE'
# Not tracked content, or content about other projects.
EXCLUDE=(':!scripts/lib/env-names.sh' ':!scripts/check-env-names.sh' ':!scripts/migrate-env-names.sh' ':!docs/archive/agent-servers' ':!.mcp.json' ':!*lock*')

failed=0

old=()
for n in "${OLD_ENV_NAMES[@]}"; do
  case " $DUAL_USE " in *" $n "*) continue ;; esac
  old+=("$n")
done
pattern="$(IFS='|'; echo "${old[*]}")"
if hits="$(git grep -nwE "$pattern" -- . "${EXCLUDE[@]}")"; then
  echo "unprefixed names from before the SFCT_ rename:" >&2
  echo "$hits" >&2
  failed=1
fi

# Hard cutover: the working-title prefix is not read by anything, so no tracked file may still carry it.
if hits="$(git grep -n 'AIATM_' -- . "${EXCLUDE[@]}")"; then
  echo "names with the old AIATM_ prefix, now SFCT_ (scripts/migrate-env-names.sh renames an env file):" >&2
  echo "$hits" >&2
  failed=1
fi

stale="$(printf '%s\n' "${STALE_ENV_NAMES[@]}" | cut -d: -f1 | grep '^SFCT_' | paste -sd'|')"
if hits="$(git grep -nwE "$stale" -- . "${EXCLUDE[@]}")"; then
  echo "names from the first SFCT_ pass that a tool defines (STALE_ENV_NAMES in scripts/lib/env-names.sh):" >&2
  echo "$hits" >&2
  failed=1
fi

if hits="$(git grep -nE '(^|[^A-Za-z0-9_])(GITHUB|GITLAB)_TOKEN=' -- scripts stacks python workflows web ':!scripts/lib/env-names.sh' ':!scripts/check-env-names.sh' ':!scripts/migrate-env-names.sh' ':!scripts/deploy-workflows.sh')"; then
  echo "GITHUB_TOKEN and GITLAB_TOKEN are filled from SFCT_GIT_TOKEN by export_git_tool_token only:" >&2
  echo "$hits" >&2
  failed=1
fi

# file<TAB>name for every variable read in a place this check understands
read_names() {
  git grep -noE '^[# ]*[A-Z][A-Z0-9_]+=' -- '*.env' '*.env.example' | sed -E 's/^([^:]+):[0-9]+:[# ]*([A-Z0-9_]+)=$/\1\t\2/'
  git grep -noE '\$\{[A-Z][A-Z0-9_]*|^ +- [A-Z][A-Z0-9_]*(=|$)' -- 'stacks/*/compose*.yaml' | sed -E 's/^([^:]+):[0-9]+:[ -]*\$?\{?([A-Z0-9_]+).*$/\1\t\2/'
  git grep -noE '(environ(\.get)?[[(]|getenv\()"[A-Z][A-Z0-9_]*"' -- 'python/*.py' | sed -E 's/^([^:]+):[0-9]+:.*"([A-Z0-9_]+)"$/\1\t\2/'
  git grep -noE '\$env\.[A-Z][A-Z0-9_]*' -- 'workflows/*.json' | sed -E 's/^([^:]+):[0-9]+:\$env\.([A-Z0-9_]+)$/\1\t\2/'
  git grep -noE 'process\.env\.[A-Z][A-Z0-9_]*' -- 'web/*.ts' 'web/src' | sed -E 's/^([^:]+):[0-9]+:process\.env\.([A-Z0-9_]+)$/\1\t\2/'
}
bad="$(read_names | sort -u | awk -F'\t' '$2 !~ /^SFCT_/' | while IFS=$'\t' read -r file name; do
  [[ "$name" =~ $EXTERNAL ]] || printf '%s: %s\n' "$file" "$name"
done)"
if [ -n "$bad" ]; then
  echo "variables read here that are neither SFCT_* nor in EXTERNAL (scripts/check-env-names.sh):" >&2
  echo "$bad" >&2
  failed=1
fi

[ "$failed" = 0 ] && echo "env names ok"
exit "$failed"
