# shellcheck shell=bash
# Sourced by <domain>/drive.sh after env.sh. chrome-devtools-axi helpers that write evidence beside the Playwright run:
# <run-dir>/axi/{transcript.log,screenshots/,data/}.
# Selectors are CSS because `run` scripts take CSS or fresh @refs, and refs go stale between commands.

AXI_SHOTS=0

# axi_init <domain> - sets up the evidence directory and the exit hook that stops the browser and the runs this driver started.
axi_init() {
	AIATM_VERIFY_DOMAIN="$1"
	AIATM_VERIFY_RUN_ID="${AIATM_VERIFY_RUN_ID:-$(date +%Y%m%d-%H%M%S)}"
	AIATM_VERIFY_RUN_DIR="${AIATM_VERIFY_RUN_DIR:-$AIATM_VERIFY_EVIDENCE_DIR/$AIATM_VERIFY_DOMAIN/$AIATM_VERIFY_RUN_ID}"
	export AIATM_VERIFY_DOMAIN AIATM_VERIFY_RUN_ID AIATM_VERIFY_RUN_DIR
	AXI_DIR="$AIATM_VERIFY_RUN_DIR/axi"
	mkdir -p "$AXI_DIR/screenshots" "$AXI_DIR/data"
	set -euo pipefail
	trap axi_finish EXIT
	axi_log "chrome-devtools-axi session $CHROME_DEVTOOLS_AXI_SESSION, app $AIATM_VERIFY_WEB_URL"
}

# Runs on every exit: stops our browser session, and cancels the runs this driver started so no ticket stays held.
axi_finish() {
	local status=$?
	trap - EXIT
	set +e
	chrome-devtools-axi stop >/dev/null 2>&1
	local id
	for id in "${AXI_RUNS[@]:-}"; do
		[ -n "$id" ] && curl -s -m 20 -X POST "$AIATM_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' \
			-d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null
	done
	axi_log "$([ $status = 0 ] && echo 'DONE passed' || echo "DONE failed (exit $status)")"
	exit $status
}
AXI_RUNS=()

axi_log() {
	echo "[+${SECONDS}s] $*" | tee -a "$AXI_DIR/transcript.log"
}

# JSON string literal, for embedding a value in a `run` script.
axi_str() { jq -Rn --arg s "$1" '$s'; }

axi_open() {
	axi_log "STEP open $1"
	chrome-devtools-axi run >/dev/null <<AXI
await page.open($(axi_str "$1"));
AXI
}

axi_click() {
	axi_log "STEP click $1"
	chrome-devtools-axi run >/dev/null <<AXI
await page.click($(axi_str "$1"));
AXI
}

axi_fill() {
	axi_log "STEP fill $1"
	chrome-devtools-axi run >/dev/null <<AXI
await page.fill($(axi_str "$1"), $(axi_str "$2"));
AXI
}

# axi_js <expression> - prints the value of a JS expression evaluated in the page (promises are awaited).
axi_js() {
	chrome-devtools-axi eval "$1" | sed -n 's/^result: //p' | jq -r 'fromjson | if type == "string" then . else tojson end'
}

# axi_wait_for <js predicate> [seconds] - polls until the predicate is truthy. A click is not proof until the page changed.
axi_wait_for() {
	local deadline=$((SECONDS + ${2:-15}))
	until [ "$(axi_js "Boolean($1)" 2>/dev/null)" = true ]; do
		[ "$SECONDS" -lt "$deadline" ] || { axi_log "TIMEOUT waiting for: $1"; return 1; }
		sleep 0.5
	done
}

axi_shot() {
	AXI_SHOTS=$((AXI_SHOTS + 1))
	local file
	file="$AXI_DIR/screenshots/$(printf '%02d' "$AXI_SHOTS")-$1.png"
	chrome-devtools-axi screenshot "$file" >/dev/null
	axi_log "SHOT $file (at $(axi_js 'location.origin + location.pathname'))"
}

axi_check() {
	axi_log "CHECK $1: observed '$2'"
	[ "$2" = "$3" ] || { axi_log "FAIL $1: expected '$3'"; return 1; }
}

axi_check_match() {
	axi_log "CHECK $1: observed '$2'"
	[[ "$2" =~ $3 ]] || { axi_log "FAIL $1: expected to match $3"; return 1; }
}

# axi_run_state <run id> - the run's state from the product's API, the second view beside the page.
axi_run_state() {
	curl -fs -m 20 "$AIATM_N8N_URL/webhook/run?id=$1" | jq -r .state
}

# axi_wait_run_state <run id> <state> [seconds] - polls the API until the run is in the state.
axi_wait_run_state() {
	local deadline=$((SECONDS + ${3:-90}))
	until [ "$(axi_run_state "$1")" = "$2" ]; do
		[ "$SECONDS" -lt "$deadline" ] || { axi_log "TIMEOUT waiting for run $1 to reach $2, last state $(axi_run_state "$1")"; return 1; }
		sleep 1
	done
}
