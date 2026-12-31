#!/usr/bin/env bash
# Intent (the dogfood pass, Build 1): `stack.sh live up` with a deployment's own targets file must refuse before it starts
# anything when a project in that file is not the repo SFCT_GITHUB_REPO names, because SFCT_GIT_TOKEN reaches only that repo.
# A stub docker that always fails stands in for the daemon, so a run that gets past the check stops at the first docker
# call and never starts a container. Needs no Docker and no account. Usage: scripts/test-stack-targets.sh
set -uo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0
sed 's/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=test/' "$root/stacks/n8n/.env.example" >"$work/n8n.env"
sed 's/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=test/' "$root/stacks/ticket-agent/.env.example" >"$work/agent.env"
mkdir "$work/bin"
printf '#!/bin/sh\necho "stub docker refused: $*" >&2\nexit 1\n' >"$work/bin/docker"
chmod +x "$work/bin/docker"
printf 'targets:\n  - id: a\n    project: AndoNorth/agent-lab\n' >"$work/agent-lab.yaml"
printf 'targets:\n  - id: a\n    project: AndoNorth/agent-lab\n  - id: b\n    project: AndoNorth/ai-atm-sandbox\n' >"$work/two.yaml"

run() { # <repo> <targets file> [action]
  SFCT_GITHUB_REPO="$1" SFCT_TARGETS_HOST_FILE="$2" SFCT_STACK_SUFFIX=-ttgt SFCT_N8N_ENV_FILE="$work/n8n.env" \
    SFCT_AGENT_ENV_FILE="$work/agent.env" PATH="$work/bin:$PATH" "$root/scripts/stack.sh" live "${3:-up}" 2>&1
}
expect() { # <name> <wanted text> <yes|no: the output holds it> <output>
  if grep -qF -- "$2" <<<"$4"; then [ "$3" = yes ] && echo "PASS  $1" || { echo "FAIL  $1"; fails=$((fails + 1)); }
  else [ "$3" = no ] && echo "PASS  $1" || { echo "FAIL  $1"; sed 's/^/      | /' <<<"$4" | head -5; fails=$((fails + 1)); }; fi
}
out="$(run AndoNorth/ai-atm-sandbox "$work/agent-lab.yaml")"
expect "a registry naming another repo is refused, naming both" "names the project AndoNorth/agent-lab, but SFCT_GITHUB_REPO is AndoNorth/ai-atm-sandbox" yes "$out"
expect "and nothing was started after that refusal" "stub docker refused" no "$out"
out="$(run AndoNorth/agent-lab "$work/two.yaml")"
expect "one project of two that differs is refused" "names the project AndoNorth/ai-atm-sandbox, but SFCT_GITHUB_REPO is AndoNorth/agent-lab" yes "$out"
expect "and nothing was started after that refusal" "stub docker refused" no "$out"
out="$(run andonorth/AGENT-LAB "$work/agent-lab.yaml")"
expect "the same repo in another case passes the check" "names the project" no "$out"
out="$(run AndoNorth/agent-lab "$work/agent-lab.yaml")"
expect "the matching repo passes the check" "names the project" no "$out"
out="$(run AndoNorth/ai-atm-sandbox "$work/agent-lab.yaml" down)"
expect "down is not held to it, so a stack can always be stopped" "names the project" no "$out"
out="$(run AndoNorth/agent-lab "$work/none.yaml")"
expect "a registry that is not a file is refused" "is not a file" yes "$out"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
