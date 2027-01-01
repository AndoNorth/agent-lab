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
printf '#!/bin/sh\necho "stub docker refused: $* targets=$SFCT_TARGETS_HOST_FILE" >&2\nexit 1\n' >"$work/bin/docker"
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
# A relative path is what the docs give, and compose would read it as a volume name, so stack.sh hands it on absolute.
out="$(cd "$work" && run AndoNorth/agent-lab agent-lab.yaml)"
expect "a relative targets path reaches docker as an absolute one" "targets=$work/agent-lab.yaml" yes "$out"

# The local code host's repo volume is seeded once, so a seed that differs from the one the stack state records must
# recreate the volumes. This stub docker logs each call, lets everything but a compose `up` succeed, and so shows what
# `up` did before it started anything.
cat >"$work/bin/docker" <<'SH'
#!/bin/sh
echo "$*" >>"$DOCKER_LOG"
case "$*" in *" up "*) exit 1 ;; esac
exit 0
SH
state="$root/stacks/.stack-state-ttgt.seed"
trap 'rm -rf "$work" "$state" "$root/stacks/.stack-state-ttgt" "$root/stacks/ticket-agent/data/local-seed-ttgt"' EXIT
seeded() { # <seed the state records> <seed asked for>
  printf '%s\n' "$1" >"$state"
  : >"$work/docker.log"
  SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local SFCT_LOCAL_GIT_SEED="$2" DOCKER_LOG="$work/docker.log" \
    SFCT_STACK_SUFFIX=-ttgt SFCT_N8N_ENV_FILE="$work/n8n.env" SFCT_AGENT_ENV_FILE="$work/agent.env" PATH="$work/bin:$PATH" \
    "$root/scripts/stack.sh" mock up 2>&1
}
out="$(seeded "" head)"
expect "a stack seeded from the sample package, started with the HEAD seed, drops its local repo volumes" "volume rm ticket-agent-ttgt_local_repo ticket-agent-ttgt_local_mrs" yes "$(cat "$work/docker.log")"
out="$(seeded head head)"
expect "a stack that already holds the HEAD seed keeps its volumes" "volume rm ticket-agent-ttgt_local_repo" no "$(cat "$work/docker.log")"
out="$(seeded head "")"
expect "going back to the sample package drops them too" "volume rm ticket-agent-ttgt_local_repo" yes "$(cat "$work/docker.log")"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
