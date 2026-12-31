#!/usr/bin/env bash
# Intent: a live pass whose check fails used to leave its run open at a gate, and the sandbox reset closed its pull request,
# so the next pass on that ticket was refused with 409 ticket_busy until someone cancelled the run by hand. The pass must
# cancel the run it started, and see it end, before it resets the sandbox, and must never cancel a run of an earlier pass.
# --keep is how a person keeps a failed pass to look at, so it leaves the run as it is.
# It runs a copy of live-pass.sh beside stubs and the real cancel_run of scripts/lib/n8n.sh, with curl replaced by a shim
# that serves n8n's run list in the shape the product answers. As the product does, a cancelled run reads CANCELLED at once
# and reads as ended (updated_at moves from its start to its end time) only on a later read. With LOSE_FIRST_CANCEL the
# shim loses the first cancel the way the product did on a stack: the run reads CANCELLED, then goes on to its gate.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fails=0
mkdir -p "$T/scripts/lib" "$T/bin"
for s in stack.sh ollama-private.sh verify-sandbox.sh check-token-leak.sh; do
  printf '#!/usr/bin/env bash\nexit 0\n' >"$T/scripts/$s"
done
# The reset keeps the run list as it found it, which is what the next pass's start depends on.
printf '#!/usr/bin/env bash\necho reset >>"%s/calls"\ncp "%s/runs.json" "%s/at-reset.json"\n' "$T" "$T" "$T" >"$T/scripts/reset-sandbox.sh"
# A check that starts its run, as check-live.sh --ticket does, and then fails.
cat >"$T/scripts/check-live.sh" <<'SH'
#!/usr/bin/env bash
curl -s -m 30 -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$2\",\"budget_preset\":\"200k\"}" >/dev/null
exit 1
SH
chmod +x "$T/scripts/"*.sh
{ printf 'n8n_load_config() { :; }\n'; sed -n '/^cancel_run() {$/,/^}$/p' "$HERE/lib/n8n.sh"; } >"$T/scripts/lib/n8n.sh"
cat >"$T/bin/curl" <<'SH'
#!/usr/bin/env bash
method=GET url="" body=""
while [ $# -gt 0 ]; do
  case "$1" in
    -X) method="$2"; shift ;;
    -d) body="$2"; shift ;;
    -H | -m) shift ;;
    http*) url="$1" ;;
  esac
  shift
done
runs="$STATE/runs.json"
case "$method $url" in
  "GET "*/webhook/tickets) echo '[{"id":"6","key":"#6","title":"BILL-202: Let customers download invoices as PDF","status":"ready"}]' ;;
  "GET "*/webhook/runs)
    if [ -e "$STATE/lose" ]; then
      jq 'map(if .state == "CANCELLED" and .updated_at == .started_at then .state = "AWAITING_PLAN_APPROVAL" | .current_step = "approve_plan" else . end)' "$runs" >"$runs.new" && mv "$runs.new" "$runs"
      rm -rf "$STATE/lose" "$STATE/ending"
    fi
    for f in "$STATE"/ending/*; do
      [ -e "$f" ] || continue
      id="$(basename "$f")"
      if [ "$(cat "$f")" = 1 ]; then echo 0 >"$f"
      else
        jq --arg id "$id" 'map(if .run_id == $id then .updated_at = "2026-12-31T01:45:06.080937+00:00" else . end)' "$runs" >"$runs.new" && mv "$runs.new" "$runs"
        rm "$f"
      fi
    done
    cat "$runs" ;;
  "GET "*/webhook/run\?id=*) jq -c --arg id "${url##*id=}" 'first(.[] | select(.run_id == $id)) // {error: "not_found"}' "$runs" ;;
  "POST "*/webhook/runs)
    id="run-$(jq -r .ticket_id <<<"$body")-2548d900"
    jq --arg id "$id" '[{run_id: $id, ticket_id: "6", ticket_key: "#6", title: "BILL-202: Let customers download invoices as PDF", state: "AWAITING_PLAN_APPROVAL", current_step: "approve_plan", spent_tokens: 409, total_tokens: 200000, cost_usd: 0, started_at: "2026-12-31T01:45:02.969544+00:00", updated_at: "2026-12-31T01:45:02.969544+00:00"}] + .' "$runs" >"$runs.new" && mv "$runs.new" "$runs"
    echo "{\"run_id\":\"$id\"}" ;;
  "POST "*/webhook/run-action)
    id="$(jq -r .run_id <<<"$body")"
    echo "$(jq -r .action <<<"$body") $id" >>"$STATE/calls"
    jq --arg id "$id" 'map(if .run_id == $id then .state = "CANCELLED" | .current_step = null else . end)' "$runs" >"$runs.new" && mv "$runs.new" "$runs"
    mkdir -p "$STATE/ending" && echo 1 >"$STATE/ending/$id"
    if [ -n "${LOSE_FIRST_CANCEL:-}" ] && [ ! -e "$STATE/lost" ]; then : >"$STATE/lost"; : >"$STATE/lose"; fi
    echo '{"state":"CANCELLED"}' ;;
  *) echo "unexpected curl $method $url" >&2; exit 99 ;;
esac
SH
chmod +x "$T/bin/curl"

# pass ARGS...: runs the copy from an empty call log, with an earlier pass's completed run on #6 and its open run on #7.
pass() {
  cp "$HERE/live-pass.sh" "$T/scripts/live-pass.sh"
  rm -rf "$T/calls" "$T/at-reset.json" "$T/ending" "$T/lose" "$T/lost"
  cat >"$T/runs.json" <<'JSON'
[{"run_id":"run-7-482d6be0","ticket_id":"7","ticket_key":"#7","title":"BILL-203: Add a currency field to the invoice model","state":"AWAITING_PLAN_APPROVAL","current_step":"approve_plan","spent_tokens":415,"total_tokens":200000,"cost_usd":0,"started_at":"2026-12-31T01:44:47.586302+00:00","updated_at":"2026-12-31T01:44:47.586302+00:00"},
 {"run_id":"run-6-7d1d2bcd","ticket_id":"6","ticket_key":"#6","title":"BILL-202: Let customers download invoices as PDF","state":"COMPLETED","current_step":null,"spent_tokens":1210,"total_tokens":200000,"cost_usd":0,"started_at":"2026-12-31T01:44:56.717967+00:00","updated_at":"2026-12-31T01:44:59.937971+00:00"}]
JSON
  out="$(cd "$T" && PATH="$T/bin:$PATH" STATE="$T" SFCT_N8N_URL=http://n8n.test "$T/scripts/live-pass.sh" "$@" 2>&1)"; rc=$?
}
check() {  # check LABEL CONDITION...
  local label="$1"
  shift
  if "$@" >/dev/null 2>&1; then echo "PASS $label"; else fails=$((fails + 1)); echo "FAIL $label"; sed 's/^/     | /' <<<"$out" | tail -8; fi
}

pass --host-ollama --ticket 6
check "a failed pass exits 1" [ "$rc" = 1 ]
check "the run the failed check started, and no other, is cancelled before the reset at the end" [ "$(tr '\n' ' ' <"$T/calls")" = "reset cancel run-6-2548d900 reset " ]
check "the reset finds the run cancelled and ended" jq -e '.[] | select(.run_id == "run-6-2548d900") | .state == "CANCELLED" and .updated_at != .started_at' "$T/at-reset.json"
check "an open run of an earlier pass is left at its gate" jq -e '.[] | select(.run_id == "run-7-482d6be0") | .state == "AWAITING_PLAN_APPROVAL"' "$T/runs.json"

LOSE_FIRST_CANCEL=1 pass --host-ollama --ticket 6
check "a cancel that is lost is sent again, and the reset waits for the run to end" [ "$(tr '\n' ' ' <"$T/calls")" = "reset cancel run-6-2548d900 cancel run-6-2548d900 reset " ]
check "after a lost cancel the reset finds the run cancelled and ended" jq -e '.[] | select(.run_id == "run-6-2548d900") | .state == "CANCELLED" and .updated_at != .started_at' "$T/at-reset.json"

pass --host-ollama --ticket 6 --keep
check "with --keep a failed pass still exits 1" [ "$rc" = 1 ]
check "with --keep nothing is cancelled and the sandbox is not reset at the end" [ "$(tr '\n' ' ' <"$T/calls")" = "reset " ]
check "with --keep the run stays at its gate" jq -e '.[] | select(.run_id == "run-6-2548d900") | .state == "AWAITING_PLAN_APPROVAL"' "$T/runs.json"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
