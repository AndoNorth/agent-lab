#!/usr/bin/env bash
# check-gitlab.sh
#
# What the GitLab code host does beyond the neutral contract that check-ports.sh covers, on the mock profile. It needs
# the stacks up with the GitLab code host: AIATM_CODEHOST_BACKEND=gitlab ./scripts/stack.sh mock up
# It calls the code host operations through n8n and reads the mock GitLab directly, so it proves the workflows' view of
# GitLab (the merge request fields, the pipeline status, the notes, the tree and raw file endpoints, GitLab's errors) and
# that GitLab ends up holding exactly one merge request and one note per marker.
#
# Usage:
#   ./scripts/check-gitlab.sh
#   AIATM_N8N_URL=http://localhost:15678 AIATM_MOCK_ADMIN_DIRECT_URL=http://localhost:18000/_admin ./scripts/check-gitlab.sh
#
# AIATM_INTEGRATION_KEY comes from the environment or stacks/n8n/.env. The mock service keeps what this leaves behind
# (a merge request on a branch of its own), and /_admin/reset clears it.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${AIATM_INTEGRATION_KEY:?AIATM_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"
: "${AIATM_MOCK_ADMIN_DIRECT_URL:=http://localhost:8000/_admin}"

INT="$AIATM_N8N_URL/webhook/int"
MOCK="${AIATM_MOCK_ADMIN_DIRECT_URL%/_admin}"
GL="$MOCK/gitlab/api/v4/projects/mock%2Fsandbox"
BRANCH="agent/check-gitlab-$(date +%s)"
MARKER='<!-- ticket-agent run=check-gitlab kind=check -->'

FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

call() {  # call NAME JSON -> STATUS and BODY, through n8n
  local out
  out="$(curl -s -m 60 -w $'\n%{http_code}' -X POST "$INT/$1" -H 'Content-Type: application/json' -H "X-Integration-Key: $AIATM_INTEGRATION_KEY" -d "$2")"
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

gitlab() { curl -s -m 20 -H 'PRIVATE-TOKEN: mock-token-not-a-secret' "$@"; }  # the mock GitLab, straight
mock_admin() { curl -s -m 20 -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/$1" -H 'Content-Type: application/json' -d "$2" >/dev/null; }

echo "gitlab check against $AIATM_N8N_URL, mock GitLab at $MOCK"
mock_admin failures '{"clear":true}'

echo "backend"
BACKEND="$(curl -s -m 10 "$AIATM_N8N_URL/webhook/profile")"
[ "$(jq -r '.codehost' <<<"$BACKEND")" = gitlab ] && pass "the stack runs the gitlab code host" \
  || { fail "the stack's code host is $(jq -r '.codehost' <<<"$BACKEND"), start it with AIATM_CODEHOST_BACKEND=gitlab"; exit 1; }

echo "merge request"
PAYLOAD="$(jq -n --arg b "$BRANCH" '{ticket_id: "2", branch: $b, title: "HOOK-102: sign payloads", body: "Opened by scripts/check-gitlab.sh"}')"
call codehost-open-mr "$PAYLOAD"
expect "open-mr maps the iid, the web url, the sha and the opened state, with no ci before any pipeline" 200 \
  '(.id | test("^[0-9]+$")) and (.url | startswith("http")) and .branch == "'"$BRANCH"'" and .base == "main" and .state == "open" and (.head_sha | test("^[0-9a-f]{40}$")) and (has("ci") | not)'
MR="$(jq -r '.id' <<<"$BODY")"
call codehost-open-mr "$PAYLOAD"
expect "the same branch again is the one merge request" 200 ".id == \"$MR\""
[ "$(gitlab "$GL/merge_requests?source_branch=$BRANCH&state=all" | jq 'length')" = 1 ] \
  && pass "GitLab holds one merge request for the branch" || fail "GitLab holds a different number of merge requests for $BRANCH"
call codehost-open-mr "$(jq '.base = "develop"' <<<"$PAYLOAD")"
expect "an open merge request is returned as it is, whatever base is asked for" 200 ".id == \"$MR\" and .base == \"main\""

echo "pipeline status becomes ci"
for pair in success:passing failed:failing running:pending pending:pending created:pending canceled:failing skipped:none manual:none; do
  gl="${pair%%:*}" want="${pair##*:}"
  mock_admin gitlab/merge-request "{\"branch\":\"$BRANCH\",\"pipeline\":\"$gl\"}"
  call codehost-get-mr "{\"mr_id\":\"$MR\"}"
  if [ "$want" = none ]; then
    expect "a $gl pipeline gives no ci" 200 'has("ci") | not'
  else
    expect "a $gl pipeline is ci $want" 200 ".ci == \"$want\""
  fi
done
mock_admin gitlab/merge-request "{\"branch\":\"$BRANCH\",\"pipeline\":null}"
call codehost-get-mr "{\"mr_id\":\"$MR\"}"
expect "a project with no pipeline gives no ci" 200 'has("ci") | not'

echo "merge request state"
for pair in merged:merged closed:closed opened:open; do
  gl="${pair%%:*}" want="${pair##*:}"
  mock_admin gitlab/merge-request "{\"branch\":\"$BRANCH\",\"state\":\"$gl\"}"
  call codehost-get-mr "{\"mr_id\":\"$MR\"}"
  expect "a $gl merge request is $want" 200 ".state == \"$want\""
done

echo "notes"
call codehost-comment-mr "$(jq -n --arg m "$MR" --arg k "$MARKER" '{mr_id: $m, body: "first write", marker: $k}')"
expect "comment-mr creates a note" 200 '.comment_id | test("^[0-9]+$")'
NOTE="$(jq -r '.comment_id' <<<"$BODY")"
call codehost-comment-mr "$(jq -n --arg m "$MR" --arg k "$MARKER" '{mr_id: $m, body: "second write", marker: $k}')"
expect "a repeated marker updates the same note" 200 ".comment_id == \"$NOTE\""
NOTES="$(gitlab "$GL/merge_requests/$MR/notes")"
[ "$(jq 'length' <<<"$NOTES")" = 1 ] && [ "$(jq -r '.[0].body' <<<"$NOTES")" = "$(printf 'second write\n\n%s' "$MARKER")" ] \
  && pass "GitLab holds one note, with the second text and the marker" || fail "the notes on GitLab are not one note with the second text: ${NOTES:0:240}"
# Two notes with one marker, as a race between two retries leaves them: the next write updates the oldest.
gitlab -X POST "$GL/merge_requests/$MR/notes" -H 'Content-Type: application/json' -d "$(jq -n --arg k "$MARKER" '{body: ("a stray copy\n\n" + $k)}')" >/dev/null
call codehost-comment-mr "$(jq -n --arg m "$MR" --arg k "$MARKER" '{mr_id: $m, body: "third write", marker: $k}')"
expect "with two notes carrying the marker the oldest is updated" 200 ".comment_id == \"$NOTE\""
# Two first writes at the same moment, each of which lists no note and creates one: both then keep the oldest and delete the other.
RACE='<!-- ticket-agent run=check-gitlab kind=race -->'
for _ in 1 2; do
  curl -s -m 60 -o /dev/null -X POST "$INT/codehost-comment-mr" -H 'Content-Type: application/json' -H "X-Integration-Key: $AIATM_INTEGRATION_KEY" \
    -d "$(jq -n --arg m "$MR" --arg k "$RACE" '{mr_id: $m, body: "raced write", marker: $k}')" &
done
wait
[ "$(gitlab "$GL/merge_requests/$MR/notes" | jq --arg k "$RACE" '[.[] | select(.body | contains($k))] | length')" = 1 ] \
  && pass "two simultaneous first writes leave one note" || fail "two simultaneous first writes left more than one note"
call codehost-comment-mr "$(jq -n --arg m "$MR" '{mr_id: $m, body: "no marker"}')"
expect "a note with no marker is created each time" 200 '.comment_id | test("^[0-9]+$")'

echo "digest"
call codehost-get-digest '{"hint_paths":["src/acme/webhooks.py","README.md","no/such/file.py"]}'
expect "get-digest lists files, reads the readme and the hinted files, and skips a missing one" 200 \
  '.default_branch == "main" and (.files | index("src/acme/webhooks.py")) != null and (.files | index("README.md")) != null and (.readme | length) > 0 and ([.snippets[].path] == ["src/acme/webhooks.py", "README.md"])'
RAW="$(gitlab "$GL/repository/files/src%2Facme%2Fwebhooks.py/raw?ref=main")"
[ "$(jq -r '.snippets[0].text' <<<"$BODY")" = "$RAW" ] && pass "a snippet is the raw file" || fail "the snippet of src/acme/webhooks.py is not the raw file"
call codehost-get-digest '{"hint_paths":"src/acme/webhooks.py"}'
expect "hint_paths that is not a list is a non-retryable 400" 400 '.error.retryable == false'

echo "errors"
call codehost-get-mr '{"mr_id":"99999"}'
expect "an unknown merge request is a non-retryable 404" 404 '.error.retryable == false and .error.status == 404'
call codehost-get-mr '{"mr_id":"x/y"}'
expect "an mr_id that is not an iid is a non-retryable 400" 400 '.error.retryable == false'
mock_admin failures '{"target":"codehost","mode":"429","count":1}'
call codehost-get-mr "{\"mr_id\":\"$MR\"}"
expect "a 429 is retryable and carries the Retry-After wait" 429 '.error.retryable == true and .error.retry_after_s == 2 and (.error.message | startswith("GitLab rate limit"))'
mock_admin failures '{"target":"codehost","mode":"403_rate_limit","count":1}'
call codehost-get-mr "{\"mr_id\":\"$MR\"}"
expect "GitLab has no secondary limit, so the injected 403 limit arrives as its 429" 429 '.error.retryable == true and .error.retry_after_s > 0'
for mode in 500 503; do
  mock_admin failures "{\"target\":\"codehost\",\"mode\":\"$mode\",\"count\":1}"
  call codehost-get-mr "{\"mr_id\":\"$MR\"}"
  expect "a $mode is retryable" "$mode" '.error.retryable == true'
done
mock_admin failures '{"clear":true}'

echo "a merge request call that fails once"
# Issue 8 of the mock tracker carries sim:flaky-mr, and the first merge request call for each of its branches answers 500.
FLAKY="$(jq -n --arg b "agent/8-$(date +%s | tail -c 9)" '{ticket_id: "8", branch: $b, title: "BILL-204", body: "flaky"}')"
call codehost-open-mr "$FLAKY"
expect "the first create is a retryable 500" 500 '.error.retryable == true'
call codehost-open-mr "$FLAKY"
expect "the retry opens the merge request" 200 '.state == "open"'

echo
if [ "$FAILS" -eq 0 ]; then echo "All GitLab checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
