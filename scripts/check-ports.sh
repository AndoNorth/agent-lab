#!/usr/bin/env bash
# check-ports.sh
#
# Checks that a tracker and a code host behave as the port contract says, whichever backend serves them.
# The same script runs against `live` (a real sandbox repo) and `mock`, and later against the file,
# local, GitLab and JIRA backends, because it only speaks the neutral operations.
#
# Usage:
#   ./scripts/check-ports.sh <tracker-base-url> <codehost-base-url> [options]
#
#   --ticket ID         an existing ticket to read and relabel (default 2)
#   --branch NAME       a branch that exists on the code host, for the pull request checks (default
#                       agent/check-ports-<time> with --mock-admin, otherwise those checks are skipped)
#   --mock-admin URL    the mock service's /_admin URL. Turns on the rate-limit mapping check, which uses
#                       failure injection and so cannot run against a real service. Also turns on the author checks,
#                       which make issues by other authors on the mock GitHub
#
# Examples:
#   ./scripts/check-ports.sh http://localhost:5678/webhook/int http://localhost:5678/webhook/int \
#       --mock-admin http://localhost:8000/_admin
#   ./scripts/check-ports.sh http://localhost:5678/webhook/int http://localhost:5678/webhook/int \
#       --ticket 1 --branch agent/1-ab12cd34
#
# The check relabels the ticket it is given and puts it back as it found it. A tracker that is read-only (its tickets
# carry `read_only: true`) is not relabelled: its writes must answer the read-only result, and the ticket must read the same.
# Otherwise the check leaves one comment carrying a fixed marker, which later runs update in place, so repeated runs do
# not add comments.
# SFCT_INTEGRATION_KEY comes from the environment or stacks/n8n/.env.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"

TRACKER="${1:-}"
CODEHOST="${2:-}"
[ -n "$TRACKER" ] && [ -n "$CODEHOST" ] || { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2; }
shift 2
TICKET=2
BRANCH=""
MOCK_ADMIN=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket) TICKET="$2"; shift 2 ;;
    --branch) BRANCH="$2"; shift 2 ;;
    --mock-admin) MOCK_ADMIN="$2"; shift 2 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
[ -n "$BRANCH" ] || [ -z "$MOCK_ADMIN" ] || BRANCH="agent/check-ports-$(date +%s)"

if [ -z "${SFCT_INTEGRATION_KEY:-}" ]; then
  SFCT_INTEGRATION_KEY="$(env_file_value SFCT_INTEGRATION_KEY)"
fi
: "${SFCT_INTEGRATION_KEY:?SFCT_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"

FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
skip() { echo "  SKIP  $1"; }

# call BASE NAME JSON [KEY]  ->  STATUS and BODY. KEY defaults to the integration key, "-" sends none.
call() {
  local base="$1" name="$2" data="$3" key="${4-$SFCT_INTEGRATION_KEY}" out
  local args=(-s -m 60 -w $'\n%{http_code}' -X POST "$base/$name" -H 'Content-Type: application/json' -d "$data")
  # curl sends an empty header only with the trailing-semicolon form.
  if [ -z "$key" ]; then args+=(-H "X-Integration-Key;"); elif [ "$key" != "-" ]; then args+=(-H "X-Integration-Key: $key"); fi
  out="$(curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

expect() {  # expect DESCRIPTION STATUS JQ_FILTER
  if [ "$STATUS" = "$2" ] && [ "$(jq -r "${3:-true}" <<<"$BODY" 2>/dev/null)" = "true" ]; then
    pass "$1"
  else
    fail "$1 (status $STATUS, body: ${BODY:0:240})"
  fi
}

mock() { curl -s -X POST "$MOCK_ADMIN/$1" -H 'Content-Type: application/json' -d "$2" >/dev/null; }

echo "port check: tracker $TRACKER, code host $CODEHOST, ticket $TICKET"

echo "tracker"
call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}"
expect "tracker-get-issue returns a Ticket" 200 \
  '(["id","key","title","body","url","status","labels","acceptance_criteria"] - keys) == [] and (.labels | type) == "array" and (.acceptance_criteria | type) == "array"'
START_STATUS="$(jq -r '.status // empty' <<<"$BODY")"
# A read-only tracker (JIRA) marks its tickets, and answers a write with the read-only result instead of applying it.
READ_ONLY="$(jq -r '.read_only // false' <<<"$BODY")"

call "$TRACKER" tracker-list-issues '{"status":"ready","limit":5}'
expect "tracker-list-issues returns TicketSummary rows without a body" 200 \
  'type == "array" and length <= 5 and all(.[]; has("id") and has("key") and has("title") and (has("body") | not))'

# A tracker that knows who wrote a ticket refuses one by an untrusted author with a plain reason; the mock GitHub can
# make issues by any author_association. The ticket under check is the owner's, so it carries no refusal.
if [ -n "$MOCK_ADMIN" ]; then
  call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}"
  expect "a ticket by the repository owner carries no start_refusal" 200 '(has("start_refusal") | not)'
  made=()
  for assoc in NONE MEMBER COLLABORATOR; do
    n="$(curl -s -X POST "$MOCK_ADMIN/github/issue" -H 'Content-Type: application/json' \
      -d "{\"title\":\"port check, $assoc author\",\"login\":\"port-check-$assoc\",\"author_association\":\"$assoc\"}" | jq -r '.number')"
    made+=("$n")
    call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$n\"}"
    if [ "$assoc" = NONE ]; then
      expect "tracker-get-issue gives a ticket by a stranger a start_refusal that names the author" 200 \
        '(.start_refusal | type == "string") and (.start_refusal | contains("port-check-NONE")) and .title == "port check, NONE author"'
    else
      expect "tracker-get-issue gives a ticket by a $assoc no start_refusal" 200 '(has("start_refusal") | not)'
    fi
  done
  call "$TRACKER" tracker-list-issues '{"status":"ready","limit":100}'
  # Only the tickets made here are judged, so an issue left in a kept mock by another check does not count.
  expect "tracker-list-issues marks the stranger's ticket with a start_refusal and not the member's or collaborator's" 200 \
    "[.[] | select(.id == \"${made[0]}\" or .id == \"${made[1]}\" or .id == \"${made[2]}\") | {id, refused: has(\"start_refusal\")}] == [{id: \"${made[0]}\", refused: true}, {id: \"${made[1]}\", refused: false}, {id: \"${made[2]}\", refused: false}]"
  for n in "${made[@]}"; do curl -s -X DELETE "$MOCK_ADMIN/github/issue/$n" >/dev/null; done
else
  skip "the author checks need --mock-admin (a mock GitHub that can make issues by other authors)"
fi

call "$TRACKER" tracker-get-issue '{"ticket_id":"99999999"}'
expect "an unknown ticket is a non-retryable 404" 404 '.error.retryable == false and .error.status == 404'

if [ "$READ_ONLY" = true ]; then
  for status in running in-review; do
    call "$TRACKER" tracker-set-status "{\"ticket_id\":\"$TICKET\",\"status\":\"$status\"}"
    expect "tracker-set-status $status on a read-only tracker answers the read-only result (200, applied false)" 200 '.read_only == true and .applied == false'
  done
  call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}"
  expect "the ticket is unchanged after the skipped writes" 200 ".status == $(jq -c '.status' <<<"$BODY")"
else
  for status in running running in-review; do
    call "$TRACKER" tracker-set-status "{\"ticket_id\":\"$TICKET\",\"status\":\"$status\"}"
    expect "tracker-set-status $status answers the status" 200 ".status == \"$status\""
  done
  call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}"
  expect "set-status converges: the ticket reads in-review after running twice" 200 '.status == "in-review"'
fi
call "$TRACKER" tracker-set-status "{\"ticket_id\":\"$TICKET\",\"status\":\"nonsense\"}"
expect "an unknown status is a non-retryable 400" 400 '.error.retryable == false'

MARKER='<!-- ticket-agent run=check-ports kind=check -->'
if [ "$READ_ONLY" = true ]; then
  call "$TRACKER" tracker-comment "{\"ticket_id\":\"$TICKET\",\"body\":\"port check, first write\",\"marker\":\"$MARKER\"}"
  expect "tracker-comment on a read-only tracker answers the read-only result (200, applied false)" 200 '.read_only == true and .applied == false and (has("comment_id") | not)'
else
  call "$TRACKER" tracker-comment "{\"ticket_id\":\"$TICKET\",\"body\":\"port check, first write\",\"marker\":\"$MARKER\"}"
  expect "tracker-comment creates a comment" 200 '.comment_id | type == "string"'
  FIRST="$(jq -r '.comment_id' <<<"$BODY")"
  call "$TRACKER" tracker-comment "{\"ticket_id\":\"$TICKET\",\"body\":\"port check, second write\",\"marker\":\"$MARKER\"}"
  expect "a repeated marker updates the same comment" 200 ".comment_id == \"$FIRST\""
fi

echo "code host"
call "$CODEHOST" codehost-get-digest '{"hint_paths":["README.md"]}'
expect "codehost-get-digest returns the digest" 200 \
  '(["default_branch","files","readme","snippets"] - keys) == [] and (.files | length) > 0 and (.default_branch | length) > 0'

if [ -n "$BRANCH" ]; then
  PAYLOAD="$(jq -n --arg t "$TICKET" --arg b "$BRANCH" '{ticket_id: $t, branch: $b, title: "Port check", body: "Opened by scripts/check-ports.sh"}')"
  call "$CODEHOST" codehost-open-mr "$PAYLOAD"
  expect "codehost-open-mr returns an Mr" 200 \
    '(["id","url","branch","base","title","state","head_sha"] - keys) == [] and .state == "open"'
  MR="$(jq -r '.id' <<<"$BODY")"
  MR_URL="$(jq -r '.url' <<<"$BODY")"
  call "$CODEHOST" codehost-open-mr "$PAYLOAD"
  expect "opening the same branch twice returns the one MR" 200 ".id == \"$MR\""
  call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
  expect "codehost-get-mr reads it back" 200 ".id == \"$MR\" and .branch == \"$BRANCH\" and .state == \"open\""
  expect "an Mr carries ci only as passing, failing or pending" 200 '(has("ci") | not) or (.ci | IN("passing", "failing", "pending"))'
  expect "an Mr carries checks only as named passing, failing or pending entries with an optional summary string, and pipeline_url only as a string" 200 '((has("checks") | not) or all(.checks[]; (.name | type == "string") and (.state | IN("passing", "failing", "pending")) and ((has("summary") | not) or (.summary | type == "string")))) and ((has("pipeline_url") | not) or (.pipeline_url | type == "string"))'
  if [ -n "$MOCK_ADMIN" ]; then
    # On a private repo a fine-grained GitHub token has no Checks permission, so the CI read answers 403; with no Actions runs either, the pull request is read without checks.
    mock github/check-runs '{"forbidden":true}'
    call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
    expect "codehost-get-mr reads the Mr without checks when the CI read is forbidden and the commit has no Actions runs" 200 ".id == \"$MR\" and (has(\"checks\") | not)"
    # The Actions fallback is GitHub's, and the mock GitHub is what it reads, so a GitLab code host skips it.
    if [[ "$MR_URL" == */pull/* ]]; then
      # With a token that has Actions read, the same pull request's CI is read from its workflow runs' jobs instead.
      mock github/actions-runs '{"runs":[{"name":"CI","status":"completed","conclusion":"failure","jobs":[{"name":"build","status":"completed","conclusion":"failure","steps":[{"name":"Set up","conclusion":"success"},{"name":"Run tests","conclusion":"failure"}]},{"name":"lint","status":"completed","conclusion":"success"},{"name":"docs only","status":"completed","conclusion":"skipped"}]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a refused check-runs read falls back to the Actions jobs: a failing job fails the Mr with its failed step, a skipped job is no check" 200 '.ci == "failing" and .checks == [{name:"build",state:"failing",summary:"Failed step: Run tests"},{name:"lint",state:"passing"}] and (.pipeline_url | test("/actions/runs/[0-9]+/job/[0-9]+$"))'
      mock github/actions-runs '{"runs":[{"name":"CI","status":"in_progress","conclusion":null,"jobs":[{"name":"build","status":"completed","conclusion":"success"},{"name":"lint","status":"queued","conclusion":null}]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a job still running leaves the Actions fallback pending" 200 '.ci == "pending" and (.checks | map(.state) == ["passing","pending"])'
      mock github/actions-runs '{"runs":[{"name":"CI","status":"completed","conclusion":"success","jobs":[{"name":"build","status":"completed","conclusion":"success"}]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "passing Actions jobs make the Mr passing" 200 '.ci == "passing" and .checks == [{name:"build",state:"passing"}]'
      # A title edit starts a new run of the same workflow: the newer run answers for the shared job name.
      mock github/actions-runs '{"runs":[{"name":"Titles","status":"completed","conclusion":"failure","jobs":[{"name":"PR title","status":"completed","conclusion":"failure"}]},{"name":"Titles","status":"completed","conclusion":"success","jobs":[{"name":"PR title","status":"completed","conclusion":"success"}]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "of two runs sharing a job name the newer one answers, so a fixed title passes" 200 '.ci == "passing" and .checks == [{name:"PR title",state:"passing"}]'
      # A run with no job yet stands for itself, and one that never started is a failure.
      mock github/actions-runs '{"runs":[{"name":"CI","status":"queued","conclusion":null,"jobs":[]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a queued run with no jobs is a pending check under the workflow's name" 200 '.ci == "pending" and .checks == [{name:"CI",state:"pending"}]'
      mock github/actions-runs '{"runs":[{"name":"CI","status":"completed","conclusion":"startup_failure","jobs":[]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a run that never started fails the Mr" 200 '.ci == "failing" and .checks == [{name:"CI",state:"failing"}]'
      mock github/actions-runs '{"forbidden":true}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a token with neither read still reads the Mr, without checks" 200 ".id == \"$MR\" and (has(\"checks\") | not) and (has(\"ci\") | not)"
      mock github/actions-runs '{"forbidden":false}'
      mock github/actions-runs '{"runs":[]}'
      mock github/check-runs '{"forbidden":false}'
      mock github/check-runs '{"runs":[{"name":"classic","status":"completed","conclusion":"success"}]}'
      mock github/actions-runs '{"runs":[{"name":"CI","status":"completed","conclusion":"failure","jobs":[{"name":"actions-only","status":"completed","conclusion":"failure"}]}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a readable check-runs answer is used and the Actions runs, which would fail the Mr, do not change it" 200 '.checks == [{name:"classic",state:"passing"}] and .ci == "passing"'
      # Each workflow run files its own check runs, so a title edit adds a second PR title run to the same commit.
      # These are a real agent-lab commit's check runs, newest first as GitHub lists them: the older PR title run failed.
      mock github/check-runs '{"runs":[{"name":"Main subjects","status":"completed","conclusion":"skipped"},{"name":"PR title","status":"completed","conclusion":"success"},{"name":"Main subjects","status":"completed","conclusion":"skipped"},{"name":"Python tests","status":"completed","conclusion":"success"},{"name":"Mock stack checks","status":"completed","conclusion":"success"},{"name":"Web tests, lint and build","status":"completed","conclusion":"success"},{"name":"Workspace template and agent-lab layer","status":"completed","conclusion":"success"},{"name":"PR title","status":"completed","conclusion":"failure"}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "of check runs sharing a name the newest answers, so a title fixed by an edit no longer fails the Mr" 200 '.ci == "passing" and (.checks | sort_by(.name)) == [{name:"Main subjects",state:"passing"},{name:"Mock stack checks",state:"passing"},{name:"PR title",state:"passing"},{name:"Python tests",state:"passing"},{name:"Web tests, lint and build",state:"passing"},{name:"Workspace template and agent-lab layer",state:"passing"}]'
      mock github/check-runs '{"runs":[{"name":"PR title","status":"completed","conclusion":"failure"},{"name":"PR title","status":"completed","conclusion":"success"}]}'
      call "$CODEHOST" codehost-get-mr "{\"mr_id\":\"$MR\"}"
      expect "a newer failing check run fails the Mr over an older passing one of the same name" 200 '.ci == "failing" and .checks == [{name:"PR title",state:"failing"}]'
      mock github/check-runs '{"runs":[]}'
      mock github/actions-runs '{"runs":[]}'
    fi
    mock github/check-runs '{"forbidden":false}'
  fi
  call "$CODEHOST" codehost-comment-mr "{\"mr_id\":\"$MR\",\"body\":\"port check, first write\",\"marker\":\"$MARKER\"}"
  expect "codehost-comment-mr creates a comment" 200 '.comment_id | type == "string"'
  FIRST="$(jq -r '.comment_id' <<<"$BODY")"
  call "$CODEHOST" codehost-comment-mr "{\"mr_id\":\"$MR\",\"body\":\"port check, second write\",\"marker\":\"$MARKER\"}"
  expect "a repeated marker updates the same MR comment" 200 ".comment_id == \"$FIRST\""
else
  skip "pull request checks need --branch (an existing branch) or --mock-admin"
fi

echo "keys"
call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}" ""
[ "$STATUS" = 403 ] && pass "an empty integration key is rejected by the tracker (403)" || fail "an empty key returned $STATUS"
call "$CODEHOST" codehost-get-digest '{}' ""
[ "$STATUS" = 403 ] && pass "an empty integration key is rejected by the code host (403)" || fail "an empty key returned $STATUS"
call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}" "-"
[ "$STATUS" = 403 ] && pass "no integration key is rejected (403)" || fail "no key returned $STATUS"

echo "rate limits"
if [ -n "$MOCK_ADMIN" ]; then
  mock failures '{"target":"tracker","mode":"403_rate_limit","count":1}'
  call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}"
  expect "a 403 rate limit maps to a retryable 429 with a wait" 429 '.error.retryable == true and .error.retry_after_s > 0'
  mock failures '{"target":"codehost","mode":"429","count":1}'
  call "$CODEHOST" codehost-get-digest '{}'
  expect "a 429 maps to a retryable 429 with a wait" 429 '.error.retryable == true and .error.retry_after_s > 0'
  mock failures '{"target":"tracker","mode":"500","count":1}'
  call "$TRACKER" tracker-get-issue "{\"ticket_id\":\"$TICKET\"}"
  expect "a 500 is retryable" 500 '.error.retryable == true'
  mock failures '{"clear":true}'
else
  skip "rate-limit mapping needs failure injection, so it runs against the mock profile only (--mock-admin)"
fi

# Put the ticket back as it was found. A read-only tracker was never changed.
if [ -n "$START_STATUS" ] && [ "$READ_ONLY" != true ]; then
  call "$TRACKER" tracker-set-status "{\"ticket_id\":\"$TICKET\",\"status\":\"$START_STATUS\"}"
fi

echo
if [ "$FAILS" -eq 0 ]; then echo "All port checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
