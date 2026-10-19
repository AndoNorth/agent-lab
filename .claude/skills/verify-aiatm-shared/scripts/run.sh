#!/usr/bin/env bash
# Runs one domain verifier and keeps its evidence in $AIATM_VERIFY_EVIDENCE_DIR/<domain>/<run-id>/.
# Usage: run.sh <domain> [script|playwright|axi|both] [-- <arguments for the domain's scripts>]
#   script      <skill>/verify.sh, which wraps the repository's own check scripts
#   playwright  <skill>/verify.spec.ts, a scripted Playwright journey (domains with a UI)
#   axi         <skill>/drive.sh, the same journey through chrome-devtools-axi in a separate real Chrome
#   both        playwright, then axi
# With no driver, every driver the domain ships runs. Whatever follows `--` goes to prepare.sh and the driver script.
# The run fails when any driver fails, and when a secret value is found in the evidence.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

listing="$("$AIATM_VERIFY_SKILL_DIR/scripts/list-domains.sh")"
domains="$(awk '{print $1}' <<<"$listing" | tr '\n' ' ')"
domain="${1:?usage: run.sh <domain> [script|playwright|axi|both] [-- args] (domains: $domains)}"
shift
skill_dir="$AIATM_VERIFY_SKILLS_ROOT/verify-aiatm-$domain"
if [ "$domain" = shared ] || [ ! -d "$skill_dir" ] || ! grep -q "^$domain " <<<"$listing"; then
	echo "run: no domain skill verify-aiatm-$domain. Known domains:" >&2
	echo "$listing" >&2
	exit 2
fi

available=()
[ -x "$skill_dir/verify.sh" ] && available+=(script)
[ -f "$skill_dir/verify.spec.ts" ] && available+=(playwright)
[ -x "$skill_dir/drive.sh" ] && available+=(axi)
driver=""
if [ $# -gt 0 ] && [ "$1" != -- ]; then driver="$1"; shift; fi
[ "${1:-}" != -- ] || shift
args=("$@")
case "$driver" in
	"") drivers=("${available[@]}") ;;
	both) drivers=(playwright axi) ;;
	script | playwright | axi) drivers=("$driver") ;;
	*) echo "run: unknown driver '$driver' (script, playwright, axi or both)" >&2; exit 2 ;;
esac
for d in "${drivers[@]}"; do
	case " ${available[*]} " in
		*" $d "*) ;;
		*) echo "run: $domain has no $d driver (it ships: ${available[*]})" >&2; exit 2 ;;
	esac
done

export AIATM_VERIFY_DOMAIN="$domain"
export AIATM_VERIFY_RUN_ID="${AIATM_VERIFY_RUN_ID:-$(date +%Y%m%d-%H%M%S)}"
export AIATM_VERIFY_RUN_DIR="$AIATM_VERIFY_EVIDENCE_DIR/$domain/$AIATM_VERIFY_RUN_ID"
mkdir -p "$AIATM_VERIFY_RUN_DIR/data" "$AIATM_VERIFY_RUN_DIR/screenshots"
ln -sfn "$AIATM_VERIFY_RUN_ID" "$AIATM_VERIFY_EVIDENCE_DIR/$domain/latest"
redact="$AIATM_VERIFY_SKILL_DIR/scripts/secrets.sh"
transcript="$AIATM_VERIFY_RUN_DIR/transcript.log"
echo "run: $domain (${drivers[*]}) evidence -> $AIATM_VERIFY_RUN_DIR" | tee -a "$transcript"
started="$(date +%s)"

# Everything a step prints goes through the redactor into the transcript, and the exit status of the step is kept.
step() { # <label> <command...>
	local label="$1" status
	shift
	echo "== $label" | tee -a "$transcript"
	"$@" 2>&1 | "$redact" | tee -a "$transcript"
	status="${PIPESTATUS[0]}"
	echo "== $label exit $status" | tee -a "$transcript"
	return "$status"
}

status=0
declare -A results
if [ -x "$skill_dir/prepare.sh" ]; then
	step "prepare" "$skill_dir/prepare.sh" "${args[@]}" || { status=1; for d in "${drivers[@]}"; do results[$d]=skipped; done; drivers=(); }
fi
for d in "${drivers[@]}"; do
	case "$d" in
		script) step "script" "$skill_dir/verify.sh" "${args[@]}" ;;
		playwright)
			[ -d "$AIATM_VERIFY_SKILLS_ROOT/node_modules/@playwright/test" ] || { echo "run: Playwright is not installed: run $AIATM_VERIFY_SKILL_DIR/scripts/setup.sh" | tee -a "$transcript" >&2; results[$d]=fail; status=1; continue; }
			step "playwright" env AIATM_VERIFY_CHROME="$AIATM_VERIFY_CHROME" AIATM_VERIFY_WEB_URL="$AIATM_VERIFY_WEB_URL" \
				"$AIATM_VERIFY_SKILLS_ROOT/node_modules/.bin/playwright" test --config "$AIATM_VERIFY_SKILL_DIR/playwright.config.ts" --project "$domain" ;;
		axi) step "axi" "$skill_dir/drive.sh" "${args[@]}" ;;
	esac
	rc=$?
	[ "$rc" = 0 ] && results[$d]=pass || { results[$d]=fail; status=1; }
done

# What the stack looked like at the end, and on a failure what its containers said.
{
	echo "stack ${AIATM_STACK_SUFFIX}, ports from ${AIATM_VERIFY_PORT_BASE}, tracker/codehost $(verify_stack_backends)"
	for project in $(verify_projects); do
		docker ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Names}}\t{{.Status}}'
	done
} 2>&1 | "$redact" >"$AIATM_VERIFY_RUN_DIR/stack.txt"
if [ "$status" != 0 ] && verify_projects_exist; then
	mkdir -p "$AIATM_VERIFY_RUN_DIR/logs"
	for project in $(verify_projects); do
		for c in $(docker ps -aq --filter "label=com.docker.compose.project=$project"); do
			{ docker logs --tail 80 "$c" 2>&1; } | "$redact" >"$AIATM_VERIFY_RUN_DIR/logs/$(docker inspect -f '{{.Name}}' "$c" | tr -d /).log"
		done
	done
fi

# The last line of defence: a secret value anywhere in the evidence fails the run, naming the secret and the file.
if ! "$redact" --scan "$AIATM_VERIFY_RUN_DIR" 2>&1 | tee -a "$transcript" >&2; then :; fi
if [ "${PIPESTATUS[0]}" != 0 ]; then
	echo "run: a secret value is in the evidence, so the run fails" | tee -a "$transcript" >&2
	status=1
fi

verdict="$([ "$status" = 0 ] && echo PASS || echo FAIL)"
jq -n --arg domain "$domain" --arg verdict "$verdict" --arg run "$AIATM_VERIFY_RUN_ID" --arg commit "$(git -C "$AIATM_VERIFY_REPO_ROOT" rev-parse HEAD)" \
	--arg branch "$(git -C "$AIATM_VERIFY_REPO_ROOT" branch --show-current)" --arg profile "$AIATM_VERIFY_PROFILE" --arg backends "$(verify_stack_backends)" \
	--argjson started "$started" --argjson finished "$(date +%s)" \
	--argjson drivers "$(for d in "${!results[@]}"; do printf '%s\t%s\n' "$d" "${results[$d]}"; done | jq -Rn '[inputs | split("\t") | {(.[0]): .[1]}] | add // {}')" \
	'{domain: $domain, verdict: $verdict, run: $run, commit: $commit, branch: $branch, profile: $profile, backends: $backends, started: $started, finished: $finished, drivers: $drivers}' \
	>"$AIATM_VERIFY_RUN_DIR/summary.json"
echo "run: $domain $verdict - evidence in $AIATM_VERIFY_RUN_DIR" | tee -a "$transcript"
[ "$status" = 0 ]
