#!/usr/bin/env bash
# Removes the isolated stacks of checkouts that no longer exist: their containers, compose networks, labelled volumes and
# the shared ai-atm-<suffix> network. A stack whose checkout was deleted without a `stack.sh down` keeps its subnets in
# Docker's address pools, and enough of them stop every new copy from starting.
# A stack is stale only when it has containers and every compose working directory they record is gone. The directory,
# not the suffix, says whose it is: the suffix is a hash of the checkout path and cannot be turned back into one, and a
# checkout that is merely not a worktree of this repository (another clone) still has its directory.
# Only containers are read for it: Docker Compose labels its networks and volumes with the project but no working
# directory, so they cannot say whether the checkout is gone, and counting their empty one as live kept every stack.
# Never touched: a stack with any working directory still on disk, a stack with no containers (volumes left behind by
# a `down`), this checkout's own suffix, a project that is not temporal-/n8n-compose-/ticket-agent- plus the suffix `v`
# and six hex digits, volumes without the compose project label, and any network other than the compose ones of those
# projects and ai-atm-<suffix> carrying agent-lab.created-by.
# Usage: prune-stale.sh [--dry-run]   (also run by launch.sh before it starts a stack)
#   SFCT_PRUNE_ONLY="-v123456 -vabcdef"  looks at those suffixes only, for the test that must not touch real stacks
set -uo pipefail
dry=0
case "${1:-}" in --dry-run) dry=1 ;; "") ;; *) echo "prune-stale: unknown flag $1" >&2; exit 2 ;; esac
docker info >/dev/null 2>&1 || { echo "prune-stale: the docker daemon does not answer" >&2; exit 1; }

own="${SFCT_STACK_SUFFIX:-}"
P='com.docker.compose.project' W='com.docker.compose.project.working_dir'
fmt="{{.Label \"$P\"}}	{{.Label \"$W\"}}"

# "<project>\t<working dir>" for every compose container of a verify stack.
records() {
	docker ps -a --filter "label=$P" --format "$fmt" 2>/dev/null \
		| grep -E '^(temporal|n8n-compose|ticket-agent)-v[0-9a-f]{6}	' | sort -u
}

declare -A seen live
while IFS=$'\t' read -r project dir; do
	suffix="-${project##*-}"
	[ -z "${SFCT_PRUNE_ONLY:-}" ] || [[ " $SFCT_PRUNE_ONLY " == *" $suffix "* ]] || continue
	seen[$suffix]=1
	# No recorded directory, or one that is not a path on this machine, is not proof of anything: keep the stack.
	case "$dir" in /*) [ -e "$dir" ] && live[$suffix]=1 ;; *) live[$suffix]=1 ;; esac
done < <(records)

removed=0
for suffix in "${!seen[@]}"; do
	[ -z "${live[$suffix]:-}" ] && [ "$suffix" != "$own" ] || continue
	echo "prune-stale: the checkout of stack $suffix is gone$([ "$dry" = 1 ] || echo ', removing it')"
	removed=$((removed + 1))
	[ "$dry" = 0 ] || continue
	for kind in temporal n8n-compose ticket-agent; do
		project="$kind$suffix"
		docker ps -aq --filter "label=$P=$project" | xargs -r docker rm -f -v >/dev/null
		docker network ls -q --filter "label=$P=$project" | xargs -r docker network rm >/dev/null
		docker volume ls -q --filter "label=$P=$project" | xargs -r docker volume rm >/dev/null
	done
	docker network ls -q --filter "name=^ai-atm$suffix\$" --filter "label=agent-lab.created-by=stack.sh" | xargs -r docker network rm >/dev/null
done
echo "prune-stale: $removed stale stack(s)$([ "$dry" = 1 ] && echo ' found, none removed (--dry-run)')"
