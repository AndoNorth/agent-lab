#!/usr/bin/env bash
# Intent: a live pass on the sandbox repo's BUG-403 (run-5-b6104f83) passed check-live.sh although both of the agent's edits to
# src/acme/auth.py were refused: its two edits to the tests met the check that an edit is among the tool calls, nothing read
# the step's refusals, and a run that shipped the tests without the fix passed. The check must fail a run whose implement
# step had an Edit or Write refused, or whose refusals are not known, and still pass the next pass on the same ticket
# (run-5-f168430f), whose only refusal was a test command piped into tail, which the agent reran without the pipe.
# Intent: a later live pass on agent-lab's own issue 282 (run-282-14e5f4bd) failed the check with "no tool use recorded",
# although its implement job recorded its tool use and its only refusal was a Bash cd. The wrapper's run view keeps each
# row's tool_use under detail, and the check read a top-level tool_use the view never has. The shim's run view carries
# tool_use under detail only, as the wrapper answers (test_workflow.py's run page test owns that shape), so the pass on
# run-5-f168430f proves the check reads it.
# It runs a copy of check-live.sh --run beside a stub verify-sandbox.sh, with curl replaced by a shim that serves n8n's run
# view, trace and sync in the shapes the product answers, filled with what those two runs recorded. The first run's
# tool_use is its implement job's own; the second's run view was not kept, so its turns and tool_use are counted from its
# kept trace.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fails=0
mkdir -p "$T/scripts/lib" "$T/bin"
cp "$HERE/check-live.sh" "$T/scripts/check-live.sh"
printf 'n8n_load_config() { :; }\n' >"$T/scripts/lib/n8n.sh"
# GitHub agrees with the run: the label, one open pull request from the run's branch and its files.
printf '#!/usr/bin/env bash\ncat "%s/github.json"\n' "$T" >"$T/scripts/verify-sandbox.sh"
chmod +x "$T/scripts/"*.sh
cat >"$T/bin/curl" <<'SH'
#!/usr/bin/env bash
url=""
for a in "$@"; do case "$a" in http*) url="$a" ;; esac; done
case "$url" in
  */webhook/profile) echo '{"profile":"live","tracker":"github","codehost":"github","harness":"agent_runner.harness.hc_dispatch:factory","model_plan":"anthropic/claude-haiku-5-5","model_implement":"anthropic/claude-haiku-5-5"}' ;;
  */webhook/run\?id=*) cat "$FIXTURES/view.json" ;;
  */webhook/run-trace\?*step=implement*) jq -sc '{entries: .}' "$FIXTURES/trace.jsonl" ;;
  */webhook/run-sync\?id=*) echo '{"in_sync":true,"mr":{"state":"open"}}' ;;
  *) echo "unexpected curl $url" >&2; exit 99 ;;
esac
SH
chmod +x "$T/bin/curl"

# The Edit and Bash entries of each run's implement trace, with their results cut to the summary the trace keeps.
cat >"$T/refused.jsonl" <<'JSON'
{"seq":6,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/je5756cdcd05b/work/project/tests/test_auth.py","args":{"file_path":"/home/lab/.lab/worktrees/je5756cdcd05b/work/project/tests/test_auth.py"},"ok":null,"ref":null}
{"seq":7,"kind":"tool_result","tool":"Edit","category":"edit","summary":"The file /home/lab/.lab/worktrees/je5756cdcd05b/work/project/tests/test_auth.py has been updated successfully.","args":null,"ok":true,"ref":6}
{"seq":8,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/je5756cdcd05b/work/project/tests/test_auth.py","args":{"file_path":"/home/lab/.lab/worktrees/je5756cdcd05b/work/project/tests/test_auth.py"},"ok":null,"ref":null}
{"seq":9,"kind":"tool_result","tool":"Edit","category":"edit","summary":"The file /home/lab/.lab/worktrees/je5756cdcd05b/work/project/tests/test_auth.py has been updated successfully.","args":null,"ok":true,"ref":8}
{"seq":10,"kind":"tool_call","tool":"Bash","category":"bash","summary":"Bash: cd work/project && python -m pytest -q 2>&1 | tail -30","args":{"command":"cd work/project && python -m pytest -q 2>&1 | tail -30"},"ok":null,"ref":null}
{"seq":11,"kind":"tool_result","tool":"Bash","category":"bash","summary":"E + where Response(status=500, body='server error', headers={}) = login_page({'email': 'name+tag@example.com', 'password': 'correct horse'})","args":null,"ok":true,"ref":10}
{"seq":13,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/je5756cdcd05b/work/project/src/acme/auth.py","args":{"file_path":"/home/lab/.lab/worktrees/je5756cdcd05b/work/project/src/acme/auth.py"},"ok":null,"ref":null}
{"seq":14,"kind":"tool_result","tool":"Edit","category":"edit","summary":"Claude requested permissions to write to /home/lab/.lab/worktrees/je5756cdcd05b/work/project/src/acme/auth.py, but you haven't granted it yet.","args":null,"ok":false,"ref":13}
{"seq":15,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/je5756cdcd05b/work/project/src/acme/auth.py","args":{"file_path":"/home/lab/.lab/worktrees/je5756cdcd05b/work/project/src/acme/auth.py"},"ok":null,"ref":null}
{"seq":16,"kind":"tool_result","tool":"Edit","category":"edit","summary":"Claude requested permissions to write to /home/lab/.lab/worktrees/je5756cdcd05b/work/project/src/acme/auth.py, but you haven't granted it yet.","args":null,"ok":false,"ref":15}
JSON
cat >"$T/fixed.jsonl" <<'JSON'
{"seq":6,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/jd21558d40801/work/project/tests/test_auth.py","args":{"file_path":"/home/lab/.lab/worktrees/jd21558d40801/work/project/tests/test_auth.py"},"ok":null,"ref":null}
{"seq":7,"kind":"tool_result","tool":"Edit","category":"edit","summary":"The file /home/lab/.lab/worktrees/jd21558d40801/work/project/tests/test_auth.py has been updated successfully.","args":null,"ok":true,"ref":6}
{"seq":8,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/jd21558d40801/work/project/tests/test_auth.py","args":{"file_path":"/home/lab/.lab/worktrees/jd21558d40801/work/project/tests/test_auth.py"},"ok":null,"ref":null}
{"seq":9,"kind":"tool_result","tool":"Edit","category":"edit","summary":"The file /home/lab/.lab/worktrees/jd21558d40801/work/project/tests/test_auth.py has been updated successfully.","args":null,"ok":true,"ref":8}
{"seq":10,"kind":"tool_call","tool":"Bash","category":"bash","summary":"Bash: cd /home/lab/.lab/worktrees/jd21558d40801/work/project && python -m pytest -q 2>&1 | tail -n 20","args":{"command":"cd /home/lab/.lab/worktrees/jd21558d40801/work/project && python -m pytest -q 2>&1 | tail -n 20"},"ok":null,"ref":null}
{"seq":11,"kind":"tool_result","tool":"Bash","category":"bash","summary":"tail reads a file by a relative path after a cd in a compound command; which file that is cannot be resolved statically while a Read() deny rule is configured","args":null,"ok":false,"ref":10}
{"seq":12,"kind":"tool_call","tool":"Bash","category":"bash","summary":"Bash: cd /home/lab/.lab/worktrees/jd21558d40801/work/project && python -m pytest -q","args":{"command":"cd /home/lab/.lab/worktrees/jd21558d40801/work/project && python -m pytest -q"},"ok":null,"ref":null}
{"seq":13,"kind":"tool_result","tool":"Bash","category":"bash","summary":"Exit code 1","args":null,"ok":false,"ref":12}
{"seq":15,"kind":"tool_call","tool":"Edit","category":"edit","summary":"Edit /home/lab/.lab/worktrees/jd21558d40801/work/project/src/acme/auth.py","args":{"file_path":"/home/lab/.lab/worktrees/jd21558d40801/work/project/src/acme/auth.py"},"ok":null,"ref":null}
{"seq":16,"kind":"tool_result","tool":"Edit","category":"edit","summary":"The file /home/lab/.lab/worktrees/jd21558d40801/work/project/src/acme/auth.py has been updated successfully.","args":null,"ok":true,"ref":15}
{"seq":17,"kind":"tool_call","tool":"Bash","category":"bash","summary":"Bash: cd /home/lab/.lab/worktrees/jd21558d40801/work/project && python -m pytest -q","args":{"command":"cd /home/lab/.lab/worktrees/jd21558d40801/work/project && python -m pytest -q"},"ok":null,"ref":null}
{"seq":18,"kind":"tool_result","tool":"Bash","category":"bash","summary":".............. [100%]","args":null,"ok":true,"ref":17}
JSON
REFUSED_USE='{"agents":{},"calls":{"Bash":1,"Edit":4,"Read":2},"errors":{"Edit":2},"refused":{"allow:Edit":2},"scripts":{},"skills":{}}'
FIXED_USE='{"agents":{},"calls":{"Bash":3,"Edit":3,"Read":2},"errors":{"Bash":2},"refused":{"allow:Bash(cd)":1},"scripts":{},"skills":{}}'
# How the runner reports a session that ended before its result line said what the allow list refused.
UNKNOWN_USE='{"agents":{},"calls":{"Bash":1,"Edit":4,"Read":2},"errors":{"Edit":2},"refused":{},"refused_partial":true,"scripts":{},"skills":{}}'

# live RUN PR_NUMBER FILES PLAN_SPENT IMPLEMENT_SPENT TURNS TOOL_USE TRACE: runs the copy against that run at its merge request gate.
live() {
  local run="$1" pr="https://github.com/AndoNorth/ai-atm-sandbox/pull/$2"
  jq -n --arg run "$run" --arg pr "$pr" --argjson files "$3" --argjson plan "$4" --argjson impl "$5" --argjson turns "$6" --argjson use "$7" '
    ($use.calls | add) as $calls
    | {run_id: $run, state: "AWAITING_MR_REVIEW", ticket: {id: "5"}, own_claude_token: true, error: null,
       gate: {kind: "mr", mr_url: $pr, files_changed: $files},
       steps: [
         {step: "plan", iteration: 1, status: "done", tokens: $plan, detail: {model: "claude-haiku-5-5"}},
         {step: "implement", iteration: 1, status: "done", tokens: $impl,
          detail: {model: "claude-haiku-5-5", turns: $turns, tool_calls: $calls, job_id: "\($run)-implement-1", tool_use: $use}}],
       budget: {phases: {plan: {spent: $plan}, implement: {spent: $impl}}}}' >"$T/view.json"
  jq -n --arg run "$run" --arg pr "$pr" --argjson files "$3" '
    {issue: {status: "in-review"}, comments: [],
     prs: [{number: ($pr | split("/") | last | tonumber), state: "open", head: "agent/\($run | ltrimstr("run-"))", url: $pr,
            timeline_linked: true, files: [$files[] | {filename: .path, additions, deletions}]}]}' >"$T/github.json"
  cp "$8" "$T/trace.jsonl"
  out="$(PATH="$T/bin:$PATH" FIXTURES="$T" SFCT_N8N_URL=http://n8n.test "$T/scripts/check-live.sh" --run "$run" 2>&1)"; rc=$?
}
check() {  # check LABEL CONDITION...
  local label="$1"
  shift
  if "$@" >/dev/null 2>&1; then echo "PASS $label"; else fails=$((fails + 1)); echo "FAIL $label"; sed 's/^/     | /' <<<"$out" | tail -12; fi
}
has() { grep -qF -- "$1" <<<"$out"; }

live run-5-b6104f83 33 '[{"path":"tests/test_auth.py","additions":19,"deletions":1}]' 10565 21874 8 "$REFUSED_USE" "$T/refused.jsonl"
check "a run whose edits to the source were refused fails, though its edits to the tests went through" [ "$rc" = 1 ]
check "the failure names the refused rule and the file" has "FAIL  no Edit or Write was refused in the implement step (refused: allow:Edit 2; failed edits in the trace: src/acme/auth.py)"
check "it is the only check that run fails" has "1 check(s) failed."
check "the run still meets the check that an edit is among the tool calls" has "PASS  an edit is among the tool calls"

live run-5-f168430f 34 '[{"path":"src/acme/auth.py","additions":1,"deletions":1},{"path":"tests/test_auth.py","additions":15,"deletions":1}]' 11352 23054 9 "$FIXED_USE" "$T/fixed.jsonl"
check "a run whose only refusal was a Bash command passes" [ "$rc" = 0 ]
check "it passes the refusal check" has "PASS  no Edit or Write was refused in the implement step"

live run-5-b6104f83 33 '[{"path":"tests/test_auth.py","additions":19,"deletions":1}]' 10565 21874 8 "$UNKNOWN_USE" "$T/refused.jsonl"
check "a run whose refusals are not known fails" [ "$rc" = 1 ]
check "the failure says the refusals are not known" has "FAIL  no Edit or Write was refused in the implement step (refused: refusals not known;"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
