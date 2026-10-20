#!/usr/bin/env bash
# The rules of the JIRA tracker that the neutral port check cannot know: only tickets with the sandbox label are in play,
# a write is never issued, and no ticket of the (mock) JIRA changes. verify.sh runs it after check-ports.sh, when the
# stack runs the jira tracker.
# Usage: jira-checks.sh snapshot <file>          writes the state of every ticket of the mock JIRA to <file>
#        jira-checks.sh check <tracker-url> <file>  runs the checks, and compares the mock JIRA with <file>
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts/env.sh"

MOCK="http://localhost:$AIATM_MOCK_APIS_PORT/jira"
LABEL=aiatm-sandbox
# The tickets the mock labels (the six of the live seeds), and two it leaves out.
IN_PLAY="AUTH-303 BILL-203 BUG-401 BUG-403 BUG-404 HOOK-102"
OUT_OF_PLAY="HOOK-101 BILL-201"

snapshot() { curl -fs -m 20 "$MOCK/rest/api/3/search?maxResults=100&jql=" | jq -S '.issues | sort_by(.key)'; }

if [ "${1:-}" = snapshot ]; then
	snapshot >"$2"
	exit 0
fi
[ "${1:-}" = check ] || { echo "usage: jira-checks.sh snapshot <file> | check <tracker-url> <file>" >&2; exit 2; }
TRACKER="$2" BEFORE="$3"

FAILS=0 STATUS="" BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
call() { # call NAME JSON  ->  STATUS and BODY
	local out
	out="$(curl -s -m 30 -w $'\n%{http_code}' -X POST "$TRACKER/$1" -H 'Content-Type: application/json' -H "X-Integration-Key: $AIATM_INTEGRATION_KEY" -d "$2")"
	STATUS="${out##*$'\n'}" BODY="${out%$'\n'*}"
}
expect() { # expect DESCRIPTION STATUS JQ
	if [ "$STATUS" = "$2" ] && [ "$(jq -r "${3:-true}" <<<"$BODY" 2>/dev/null)" = true ]; then pass "$1"; else fail "$1 (status $STATUS, body: ${BODY:0:240})"; fi
}

echo "jira tracker: the opt-in label"
call tracker-list-issues '{"status":"ready","limit":100}'
expect "listing returns only tickets with the $LABEL label" 200 "length > 0 and all(.[]; .labels | index(\"$LABEL\"))"
listed="$(jq -r '[.[].id] | sort | join(" ")' <<<"$BODY")"
[ "$listed" = "$IN_PLAY" ] && pass "listing returns exactly the labelled tickets: $listed" || fail "listing returned '$listed', expected '$IN_PLAY'"
for key in $OUT_OF_PLAY; do
	call tracker-get-issue "{\"ticket_id\":\"$key\"}"
	expect "$key exists in JIRA without the label, and reading it is a non-retryable 404" 404 '.error.retryable == false'
done
call tracker-list-issues '{"status":"running","limit":100}'
expect "a listing under another status holds only labelled tickets in the JIRA status the scope maps to it, and none is a dispatch candidate" 200 "all(.[]; (.labels | index(\"$LABEL\")) and .tracker_status == \"In Progress\")"

echo "jira tracker: no write"
for key in $IN_PLAY; do
	call tracker-set-status "{\"ticket_id\":\"$key\",\"status\":\"done\"}"
	expect "set-status on $key answers the read-only result" 200 '.read_only == true and .applied == false'
done
call tracker-comment "{\"ticket_id\":\"HOOK-102\",\"body\":\"never written\",\"marker\":\"m\"}"
expect "comment answers the read-only result" 200 '.read_only == true and .applied == false'

echo "jira tracker: the allowlist, inside the running service"
service="ticket-agent${AIATM_STACK_SUFFIX}-jira-tracker-1"
if docker exec "$service" python - <<'PY'
import sys

from jira_tracker.acli import AcliRunner, ReadOnlyViolation

# `true` stands for acli, so a command that is let through would run and return instead of raising.
runner = AcliRunner("true")
writes = [
    ("jira", "workitem", "create", "--summary", "x", "--project", "STX", "--type", "Task"),
    ("jira", "workitem", "edit", "--key", "STX-1", "--labels", "x"),
    ("jira", "workitem", "assign", "--key", "STX-1", "--assignee", "me"),
    ("jira", "workitem", "transition", "--key", "STX-1", "--status", "Done"),
    ("jira", "workitem", "comment", "create", "--key", "STX-1", "--body", "x"),
    ("jira", "workitem", "delete", "--key", "STX-1"),
    ("jira", "auth", "logout"),
]
let_through = []
for argv in writes:
    try:
        runner.run(*argv)
        let_through.append(" ".join(argv))
    except ReadOnlyViolation:
        pass
print(f"{len(writes) - len(let_through)} of {len(writes)} write commands rejected")
sys.exit(1 if let_through else 0)
PY
then pass "the running service rejects every write command it was given"; else fail "the running service let a write command through"; fi

echo "jira tracker: nothing changed"
after="$(mktemp)"
trap 'rm -f "$after"' EXIT
snapshot >"$after"
if cmp -s "$BEFORE" "$after"; then pass "the (mock) JIRA holds the same $(jq length "$after") tickets, byte for byte, as before the checks"; else fail "the mock JIRA changed: $(diff <(jq -c '.[]' "$BEFORE") <(jq -c '.[]' "$after") | head -3)"; fi

echo
if [ "$FAILS" -eq 0 ]; then echo "All jira tracker checks passed."; else echo "$FAILS jira tracker check(s) failed."; exit 1; fi
