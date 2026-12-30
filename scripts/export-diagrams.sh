#!/usr/bin/env bash
# Regenerates docs/diagrams/*.drawio.svg from the .drawio sources, and checks them.
# Each export carries a stamp line naming the git blob id of the source it was drawn from, so whether it is
# current is read from content: it holds in a fresh clone and at any commit, where file times do not.
# Usage: export-diagrams.sh [--all]          export each diagram whose export is stale or missing (--all: every one),
#                                            then check; needs Docker
#        export-diagrams.sh --check [<rev>]  check the working tree, or the commit <rev>; no Docker
# The check fails when an export is stale or missing, an export has no source left (a renamed or deleted
# diagram), or a markdown file embeds a .drawio.svg that does not exist.
set -euo pipefail
cd "$(dirname "$0")/.."
dir=docs/diagrams
mode=export rev=""
case "${1:-}" in
--check) mode=check rev="${2:-}" ;;
--all) mode=all ;;
"") ;;
*)
	echo "usage: $0 [--all | --check [<rev>]]" >&2
	exit 2 ;;
esac
[ -z "$rev" ] || git rev-parse -q --verify "$rev^{commit}" >/dev/null || {
	echo "no commit $rev" >&2
	exit 2
}

# Each reads the commit $rev when it is set, and the working tree when not.
list() { # paths in $dir matching the regex $1
	if [ -n "$rev" ]; then
		git ls-tree --name-only "$rev" "$dir/"
	else
		for f in "$dir"/*; do [ ! -f "$f" ] || echo "$f"; done
	fi | { grep -E "$1" || true; }
}
blob() { if [ -n "$rev" ]; then git rev-parse "$rev:$1"; else git hash-object "$1"; fi; }
exists() { if [ -n "$rev" ]; then git cat-file -e "$rev:$1" 2>/dev/null; else [ -f "$1" ]; fi; }
stamp() { # the source blob id an export names, empty when it names none
	{ if [ -n "$rev" ]; then git show "$rev:$1"; else cat "$1"; fi; } 2>/dev/null |
		sed -n '1,5s/^<!-- drawio source blob: \([0-9a-f]*\) -->$/\1/p'
}
# Markdown links and img tags naming a .drawio.svg, as file:target.
embeds() {
	local re='\]\([^)[:space:]]+\.drawio\.svg\)|src="[^"]+\.drawio\.svg"'
	if [ -n "$rev" ]; then
		git grep -I -o -E "$re" "$rev" -- '*.md' | cut -d: -f2-
	else
		git grep -I -o --untracked -E "$re" -- '*.md'
	fi | sed -E 's/:(\]\(|src=")/:/; s/[)"]$//'
}
# A path relative to a directory, with . and .. segments folded away.
resolve() {
	local seg parts out=()
	IFS=/ read -ra parts <<<"$1/$2"
	for seg in "${parts[@]}"; do
		case "$seg" in
		"" | .) ;;
		..) [ ${#out[@]} -eq 0 ] || out=("${out[@]:0:${#out[@]}-1}") ;;
		*) out+=("$seg") ;;
		esac
	done
	(IFS=/ && echo "${out[*]}")
}

check() {
	local rc=0 src svg md target
	for src in $(list '\.drawio$'); do
		if ! exists "$src.svg"; then
			echo "missing: $src.svg, the export of $src"
			rc=1
		elif [ "$(stamp "$src.svg")" != "$(blob "$src")" ]; then
			echo "stale: $src.svg was not exported from the current $src"
			rc=1
		fi
	done
	for svg in $(list '\.drawio\.svg$'); do
		exists "${svg%.svg}" || {
			echo "no source: $svg has no ${svg%.svg}: delete it, and embed the diagram that replaced it where it was embedded"
			rc=1
		}
	done
	while IFS=: read -r md target; do
		case "$target" in http*://*) continue ;; esac
		exists "$(resolve "$(dirname "$md")" "$target")" || {
			echo "broken embed: $md embeds $target, which does not exist"
			rc=1
		}
	done < <(embeds)
	return "$rc"
}

if [ "$mode" = check ]; then
	check
	exit
fi

# Rootless Docker maps container uid 0 to this user and any other uid to a subordinate id that cannot write here.
user="$(id -u):$(id -g)"
case "$(docker info --format '{{json .SecurityOptions}}' 2>/dev/null)" in *name=rootless*) user=0:0 ;; esac
for src in $(list '\.drawio$'); do
	[ "$mode" = all ] || [ ! -f "$src.svg" ] || [ "$(stamp "$src.svg")" != "$(blob "$src")" ] || continue
	name="$(basename "$src")"
	docker run --rm -u "$user" -e HOME=/tmp -v "$PWD/$dir:/data" -w /data rlespinasse/drawio-desktop-headless \
		-x -f svg -e -b 10 --theme light -o "/data/$name.svg" "/data/$name"
	# The stamp goes after draw.io's XML declaration, among the first lines the check reads; the rest is kept byte for byte.
	{
		head -n 1 "$src.svg"
		echo "<!-- drawio source blob: $(blob "$src") -->"
		tail -n +2 "$src.svg"
	} >"$src.svg.tmp"
	mv "$src.svg.tmp" "$src.svg"
	echo "exported $src.svg"
done
check
