#!/usr/bin/env bash
# migrate-env-names.sh
#
# Renames the AIATM_ prefix to SFCT_, prefixes the older unprefixed variable names of an existing env file with SFCT_,
# and restores the names of the first pass that a tool defines (see scripts/lib/env-names.sh), in place.
# Takes NAME=value env files such as stacks/n8n/.env, and a settings JSON such as .claude/settings.local.json, whose
# "env" block is renamed. A name that is already prefixed is left alone, and a value is never touched.
#
# Usage: ./scripts/migrate-env-names.sh stacks/n8n/.env stacks/ticket-agent/.env .claude/settings.local.json

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/env-names.sh"
[ $# -gt 0 ] || { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2; }

for file in "$@"; do
  [ -f "$file" ] || { echo "no such file: $file" >&2; exit 1; }
  # The working-title prefix first, so the old and stale names below are matched in their SFCT_ spelling.
  case "$file" in
    *.json)
      tmp="$(mktemp)"
      jq '.env |= (if . == null then . else with_entries(if .key | startswith("AIATM_") then .key |= sub("^AIATM_"; "SFCT_") else . end) end)' "$file" >"$tmp"
      cat "$tmp" >"$file"; rm -f "$tmp" ;;
    *) sed -i -E 's/^(# *|export +)?AIATM_/\1SFCT_/' "$file" ;;
  esac
  for name in "${OLD_ENV_NAMES[@]}"; do
    new="$(new_env_name "$name")"
    case "$file" in
      *.json)
        tmp="$(mktemp)"
        jq --arg o "$name" --arg n "$new" 'if (.env // {}) | has($o) then .env |= (.[$n] = .[$o] | del(.[$o])) else . end' "$file" >"$tmp"
        cat "$tmp" >"$file"; rm -f "$tmp" ;;
      *) sed -i -E "s/^(# *|export +)?$name=/\1$new=/" "$file" ;;
    esac
  done
  for pair in "${STALE_ENV_NAMES[@]}"; do
    name="${pair%%:*}" new="${pair#*:}"
    case "$file" in
      *.json)
        tmp="$(mktemp)"
        jq --arg o "$name" --arg n "$new" 'if (.env // {}) | has($o) then .env |= (if (.[$n] // "") == "" then .[$n] = .[$o] else . end | del(.[$o])) else . end' "$file" >"$tmp"
        cat "$tmp" >"$file"; rm -f "$tmp" ;;
      *)
        if grep -qE "^(export +)?$new=" "$file"; then
          tmp="$(mktemp)"
          VAL="$(sed -n -E "s/^(export +)?$name=//p" "$file" | head -n1)" awk -v o="$name" -v n="$new" '
            $0 ~ "^(export +)?" o "=" { next }
            $0 ~ "^(export +)?" n "=$" && ENVIRON["VAL"] != "" { print substr($0, 1, index($0, "=")) ENVIRON["VAL"]; next }
            { print }' "$file" >"$tmp"
          cat "$tmp" >"$file"; rm -f "$tmp"
        else
          sed -i -E "s/^(# *|export +)?$name=/\1$new=/" "$file"
        fi ;;
    esac
  done
  echo "migrated $file"
done
