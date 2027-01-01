#!/usr/bin/env bash
# Removes the isolated stacks of checkouts that no longer exist: their containers, compose networks, labelled volumes,
# the images compose built for them, the shared ai-atm-<suffix> network and the agent-lab-checkout<suffix> volume.
# A stack whose checkout was deleted without a `stack.sh down` keeps its subnets in Docker's address pools, and enough
# of them stop every new copy from starting. One stopped by `down` keeps its volumes, and every stopped one keeps the
# images it built (ticket-agent-<suffix>-wrapper and the rest), which hold disk until they are removed.
# A stack is stale only when every directory recorded for it is gone: the compose working directory of each of its
# containers, and the checkout `stack.sh up` recorded on its agent-lab-checkout<suffix> volume
# (scripts/lib/stack-checkout.sh).
# The directory, not the suffix, says whose it is: the suffix is a hash of the checkout path and cannot be turned back
# into one, and a checkout that is merely not a worktree of this repository (another clone) still has its directory.
# Docker Compose labels its networks, its volumes and the images it builds with the project but no working directory, so
# a stack with no containers is judged by the recorded checkout alone.
# Never touched: a stack with any recorded directory still on disk, a stack with no containers and no recorded checkout
# (volumes and images a `down` left before stack.sh recorded it, or before cleanup.sh --volumes kept the record), this
# checkout's own suffix, a project that is not temporal-/n8n-compose-/ticket-agent- plus the suffix `v` and six hex
# digits, volumes and images without the compose project label, and any network other than the compose ones of those
# projects and ai-atm-<suffix> carrying agent-lab.created-by.
# Usage: prune-stale.sh [--dry-run]   (also run by launch.sh before it starts a stack)
#   SFCT_PRUNE_ONLY="-v123456 -vabcdef"  looks at those suffixes only, for the test that must not touch real stacks
set -uo pipefail
dry=0
case "${1:-}" in --dry-run) dry=1 ;; "") ;; *) echo "prune-stale: unknown flag $1" >&2; exit 2 ;; esac
docker info >/dev/null 2>&1 || { echo "prune-stale: the docker daemon does not answer" >&2; exit 1; }
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)/scripts/lib/stack-checkout.sh"

own="${SFCT_STACK_SUFFIX:-}"
P='com.docker.compose.project' W='com.docker.compose.project.working_dir'
fmt="{{.Label \"$P\"}}	{{.Label \"$W\"}}"

# "<suffix>\t<directory>": the working directory of every compose container of a verify stack, then every recorded checkout.
records() {
	docker ps -a --filter "label=$P" --format "$fmt" 2>/dev/null \
		| sed -nE 's/^(temporal|n8n-compose|ticket-agent)(-v[0-9a-f]{6})	/\2	/p'
	stack_checkout_list 2>/dev/null | grep -E '^-v[0-9a-f]{6}	'
}

# The images compose built for a project: named <project>-<service> and carrying the project's label. Found by name,
# since a label filter reads every image and takes seconds on a large store. Untagged ones, which `docker image prune`
# removes, are not looked at.
images() { # <project>
	local ref
	docker image ls --filter "reference=$1-*" --format '{{.Repository}}:{{.Tag}}' | while read -r ref; do
		[ "$(docker image inspect --format "{{index .Config.Labels \"$P\"}}" "$ref" 2>/dev/null)" != "$1" ] || echo "$ref"
	done
}

declare -A seen live
while IFS=$'\t' read -r suffix dir; do
	[ -z "${SFCT_PRUNE_ONLY:-}" ] || [[ " $SFCT_PRUNE_ONLY " == *" $suffix "* ]] || continue
	seen[$suffix]=1
	# No recorded directory, or one that is not a path on this machine, is not proof of anything: keep the stack.
	case "$dir" in /*) [ -e "$dir" ] && live[$suffix]=1 ;; *) live[$suffix]=1 ;; esac
done < <(records | sort -u)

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
		images "$project" | xargs -r docker image rm >/dev/null
	done
	docker network ls -q --filter "name=^ai-atm$suffix\$" --filter "label=agent-lab.created-by=stack.sh" | xargs -r docker network rm >/dev/null
	# The record goes only with the last volume and image, so one whose removal failed is judged again on the next run.
	left=0
	for kind in temporal n8n-compose ticket-agent; do
		left=$((left + $(docker volume ls -q --filter "label=$P=$kind$suffix" | wc -l) + $(images "$kind$suffix" | wc -l)))
	done
	[ "$left" -gt 0 ] || stack_checkout_forget "$suffix"
done
echo "prune-stale: $removed stale stack(s)$([ "$dry" = 1 ] && echo ' found, none removed (--dry-run)')"
