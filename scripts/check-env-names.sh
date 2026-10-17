#!/usr/bin/env bash
# check-env-names.sh
#
# Fails when a variable this repository owns is not prefixed AIATM_, so a name in a compose file, script or .env is
# either ours (AIATM_*) or an external tool's. Needs no stack. Two checks:
#   1. No tracked file still uses a name from OLD_ENV_NAMES (scripts/lib/env-names.sh), the names before the rename.
#   2. Every name that an env file, a compose file, a Python os.environ read, an n8n `$env.` expression or the web
#      dev server reads is AIATM_* or one of the external names below.
#
# A new external name goes in EXTERNAL with a comment on the tool that reads it, and anything else gets the prefix.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
source scripts/lib/env-names.sh

# Names an external tool reads or sets: Anthropic and Claude Code, the Ollama server, the postgres image, n8n itself,
# Temporal's SDK, docker compose, git and the process environment.
EXTERNAL='^(ANTHROPIC_|CLAUDE_|OLLAMA_|POSTGRES_(USER|PASSWORD|DB)$|N8N_(API_KEY|MCP_TOKEN|ENCRYPTION_KEY|ENFORCE_SETTINGS_FILE_PERMISSIONS|HOST|PORT|PROTOCOL|RUNNERS_ENABLED|BLOCK_ENV_ACCESS_IN_NODE)$|DB_|NODES_EXCLUDE$|NODE_ENV$|TZ$|GENERIC_TIMEZONE$|WEBHOOK_URL$|COMPOSE_|TEMPORAL_ADDRESS$|PATH$|HOME$|LANG$|GIT_(ASKPASS|TERMINAL_PROMPT|CONFIG_)|UV_|XDG_)'
# Names that keep their old spelling because a tool reads them in a few documented places.
DUAL_USE='OLLAMA OLLAMA_HOST OLLAMA_CONTEXT_LENGTH PROFILE'
# Not tracked content, or content about other projects.
EXCLUDE=(':!scripts/lib/env-names.sh' ':!scripts/check-env-names.sh' ':!scripts/migrate-env-names.sh' ':!docs/agent-servers' ':!.mcp.json' ':!*lock*')

failed=0

old=()
for n in "${OLD_ENV_NAMES[@]}"; do
  case " $DUAL_USE " in *" $n "*) continue ;; esac
  old+=("$n")
done
pattern="$(IFS='|'; echo "${old[*]}")"
if hits="$(git grep -nwE "$pattern" -- . "${EXCLUDE[@]}")"; then
  echo "unprefixed names from before the AIATM_ rename:" >&2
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
bad="$(read_names | sort -u | awk -F'\t' '$2 !~ /^AIATM_/' | while IFS=$'\t' read -r file name; do
  [[ "$name" =~ $EXTERNAL ]] || printf '%s: %s\n' "$file" "$name"
done)"
if [ -n "$bad" ]; then
  echo "variables read here that are neither AIATM_* nor in EXTERNAL (scripts/check-env-names.sh):" >&2
  echo "$bad" >&2
  failed=1
fi

[ "$failed" = 0 ] && echo "env names ok"
exit "$failed"
