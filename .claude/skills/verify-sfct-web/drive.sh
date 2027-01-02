#!/usr/bin/env bash
# The same journey as verify.spec.ts through chrome-devtools-axi in a private Chrome, with a screenshot at each step:
# Home, Start, the plan gate with a rejection, the merge request gate, Completed, the run list, and then a failed run
# that waits for Restart or Cancel, and, on a GitLab code host, the merge request row of the strip with the pipeline's checks. On the JIRA tracker it runs the read-only journey instead.
# Needs the stack and the web app from verify-sfct-shared/scripts/launch.sh --web (run.sh does that through prepare.sh).
# The Playwright spec asserts the page against the API at every step; this driver proves what a person sees and the
# state the API reports at the end. Usage: drive.sh
source "$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts/env.sh"
source "$SFCT_VERIFY_SKILL_DIR/scripts/axi-lib.sh"
axi_init web

# Whatever is on the page with this exact text, clicked the way a person would. Plain CSS cannot match text.
axi_click_text() {
	axi_log "STEP click the button '$1'"
	[ "$(axi_js "(() => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === $(axi_str "$1")); if (!b) return false; b.click(); return true })()")" = true ] \
		|| { axi_log "FAIL no button '$1' on the page"; return 1; }
}

# A start from the seeded mock tickets, with nothing left open from an earlier run.
curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null || { axi_log "FAIL the mock service did not reset"; exit 1; }
for id in $(curl -s "$SFCT_N8N_URL/webhook/runs" | jq -r '.[]? | select(.state | IN("COMPLETED","CANCELLED") | not) | .run_id'); do
	curl -s -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null
done

# On the JIRA tracker (run.sh web axi -- --tracker jira) the journey is the read-only one, then the driver is done.
if [ "$(curl -fs "$SFCT_N8N_URL/webhook/profile" | jq -r .tracker)" = jira ]; then
	axi_open "$SFCT_VERIFY_WEB_URL/"
	axi_wait_for "document.querySelectorAll('input[name=ticket]').length > 0"
	axi_check "tickets on the page equal the tickets the API lists" "$(axi_js "document.querySelectorAll('input[name=ticket]').length")" "$(curl -fs "$SFCT_N8N_URL/webhook/tickets" | jq length)"
	axi_check "the ticket without the sandbox label is not offered" "$(axi_js "document.querySelectorAll('input[name=ticket][value=HOOK-101]').length")" "0"
	axi_shot jira-home
	axi_click 'input[name=ticket][value="HOOK-102"]'
	axi_click 'input[name=preset][value="100k"]'
	axi_click_text "Start run"
	axi_wait_for "/^\/runs\/[^/]+$/.test(location.pathname)"
	run_id="$(axi_js 'location.pathname.split("/").pop()')"
	AXI_RUNS+=("$run_id")
	axi_log "run $run_id"
	axi_wait_for "document.body.textContent.includes('Waiting for your approval of the plan')" 90
	axi_check "the run's ticket is read-only, on the API" "$(curl -fs "$SFCT_N8N_URL/webhook/run?id=$run_id" | jq -r .ticket.read_only)" "true"
	axi_shot jira-plan-gate
	axi_click_text "Approve"
	axi_wait_for "document.body.textContent.includes('Waiting for your approval of the merge request')" 120
	axi_click_text "Approve"
	axi_wait_run_state "$run_id" COMPLETED 90
	curl -fs "$SFCT_N8N_URL/webhook/run?id=$run_id" >"$AXI_DIR/data/run-final.json"
	axi_wait_for "document.body.textContent.includes('The tracker is read-only')" 30
	# The page polls the run, so it can trail the API by one poll.
	axi_wait_for "document.querySelectorAll('ul[aria-label=\"Skipped tracker writes\"] li').length === $(jq '.skipped | length' "$AXI_DIR/data/run-final.json")" 30
	axi_check "skipped writes on the page equal the API" "$(axi_js "document.querySelectorAll('ul[aria-label=\"Skipped tracker writes\"] li').length")" "$(jq '.skipped | length' "$AXI_DIR/data/run-final.json")"
	axi_check "the Comment step is skipped on the API" "$(jq -r '[.steps[] | select(.step == "comment") | .status] | join(",")' "$AXI_DIR/data/run-final.json")" "skipped"
	axi_check "the page shows the Comment step as skipped" "$(axi_js "document.body.textContent.includes('Skipped: ')")" "true"
	axi_check "no out-of-sync text and no Reapply" "$(axi_js "/out of sync|Reapply status/.test(document.body.textContent)")" "false"
	axi_shot jira-completed
	axi_check "console errors on the pages visited" "$(chrome-devtools-axi console --type error | grep -c '^msgid=' || true)" "0"
	exit 0
fi

axi_open "$SFCT_VERIFY_WEB_URL/"
axi_wait_for "document.querySelectorAll('input[name=ticket]').length > 0"
axi_check "tab title" "$(axi_js 'document.title')" "agent-lab"
axi_check "profile pill" "$(axi_js "[...document.querySelectorAll('header span')].map((s) => s.textContent).find((t) => t === 'MOCK') ?? ''")" "MOCK"
axi_check "tickets on the page equal the tickets the API lists" "$(axi_js "document.querySelectorAll('input[name=ticket]').length")" \
	"$(curl -fs "$SFCT_N8N_URL/webhook/tickets" | jq length)"
axi_check "Start with nothing chosen is disabled" "$(axi_js "[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Start run').disabled")" "true"
axi_shot home

axi_click 'input[name=ticket][value="2"]'
axi_click 'input[name=preset][value="100k"]'
axi_check "Start with both chosen is enabled" "$(axi_js "[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Start run').disabled")" "false"
axi_shot start-ready

axi_click_text "Start run"
axi_wait_for "/^\/runs\/[^/]+$/.test(location.pathname)"
run_id="$(axi_js 'location.pathname.split("/").pop()')"
AXI_RUNS+=("$run_id")
axi_log "run $run_id"
axi_wait_for "document.body.textContent.includes('Waiting for your approval of the plan')" 90
axi_check "API state at the plan gate" "$(axi_run_state "$run_id")" "AWAITING_PLAN_APPROVAL"
axi_shot plan-gate

axi_click_text "Reject"
axi_wait_for "document.querySelector('[role=dialog]')?.textContent.includes('Reject the plan')"
axi_check "Send disabled before a reason" "$(axi_js "[...document.querySelectorAll('[role=dialog] button')].find((b) => b.textContent.trim() === 'Send and re-plan').disabled")" "true"
axi_click_text "Too vague"
axi_check "the chip fills the reason" "$(axi_js "document.querySelector('[role=dialog] textarea').value")" "Too vague"
axi_shot reject-dialog
axi_click_text "Send and re-plan"
axi_wait_for "!document.querySelector('[role=dialog]') && document.querySelector('pre')?.textContent.includes('Too vague')" 90
axi_wait_run_state "$run_id" AWAITING_PLAN_APPROVAL 90
axi_shot plan-after-reject

axi_click_text "Approve"
axi_wait_for "document.body.textContent.includes('Waiting for your approval of the merge request')" 120
axi_wait_run_state "$run_id" AWAITING_MR_REVIEW 60
axi_check "files changed on the page equal the API" "$(axi_js "document.querySelectorAll('ul[aria-label=\"Files changed\"] li').length")" \
	"$(curl -fs "$SFCT_N8N_URL/webhook/run?id=$run_id" | jq '.gate.files_changed | length')"
axi_shot mr-gate

axi_click_text "Approve"
axi_wait_for "document.body.textContent.includes('Open the merge request') && !document.body.textContent.includes('Waiting for your approval')" 90
axi_wait_run_state "$run_id" COMPLETED 60
curl -fs "$SFCT_N8N_URL/webhook/run?id=$run_id" >"$AXI_DIR/data/run-final.json"
axi_check "API state" "$(jq -r .state "$AXI_DIR/data/run-final.json")" "COMPLETED"
axi_check_match "the result links the merge request" "$(jq -r .result.mr_url "$AXI_DIR/data/run-final.json")" '^https?://'
axi_check "the header shows the agent time and the waiting time" "$(axi_js "/Agent worked /.test(document.body.textContent) && /Waited on a person /.test(document.body.textContent)")" "true"
axi_check "the time bar's waiting part equals the header's Waited on a person" "$(axi_js "(() => { const w = document.querySelector('[data-testid=breakdown-time-waiting]'); const h = [...document.querySelectorAll('span')].find((e) => /^Waited on a person /.test(e.textContent)); return !!w && !!h && w.textContent.replace(/^Hatched: w/, 'W') === h.textContent })()")" "true"
axi_shot completed

axi_click 'nav[aria-label=Main] a[href="/runs"]'
axi_wait_for "location.pathname === '/runs'"
axi_wait_for "document.body.textContent.includes('$run_id')"
# The list shows the run from its cached read until the next poll lands, so wait for the row to say Completed.
axi_wait_for "[...document.querySelectorAll('ul[aria-label=Runs] a')].some((a) => a.textContent.includes('$run_id') && a.textContent.includes('Completed'))"
axi_check "the run is listed as Completed" "$(axi_js "[...document.querySelectorAll('ul[aria-label=Runs] a')].find((a) => a.textContent.includes('$run_id')).textContent.includes('Completed')")" "true"
axi_shot run-list

# The board: the completed run is a card in Done, and the Board item is in the header.
axi_click 'nav[aria-label=Main] a[href="/board"]'
axi_wait_for "location.pathname === '/board'"
axi_wait_for "document.querySelector('section[aria-label=Done] a[href=\"/runs/$run_id\"]') !== null"
axi_check "the run is a card in Done" "$(axi_js "document.querySelector('section[aria-label=Done] a[href=\"/runs/$run_id\"]').textContent.includes('Completed')")" "true"
axi_shot board

# A failed run: a pull request outage that outlasts the five attempts fails it at Open MR, and it waits for the person.
dev_failures() { curl -fs -X POST "$SFCT_N8N_URL/webhook/dev/failures" -H 'Content-Type: application/json' -d "$1" >/dev/null; }
curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null
axi_open "$SFCT_VERIFY_WEB_URL/"
axi_wait_for "document.querySelectorAll('input[name=ticket]').length > 0"
axi_click 'input[name=ticket][value="7"]'
axi_click 'input[name=preset][value="100k"]'
axi_click_text "Start run"
axi_wait_for "/^\/runs\/[^/]+$/.test(location.pathname)"
failed_id="$(axi_js 'location.pathname.split("/").pop()')"
AXI_RUNS+=("$failed_id")
axi_wait_for "document.body.textContent.includes('Waiting for your approval of the plan')" 90
dev_failures '{"target":"codehost","mode":"503","until_cleared":true}'
axi_click_text "Approve"
axi_log "an outage that lasts every attempt takes about a minute"
axi_wait_for "document.body.textContent.includes('Restart or cancel the run')" 180
axi_check "API state of the failed run" "$(axi_run_state "$failed_id")" "FAILED"
axi_check "API error step" "$(curl -fs "$SFCT_N8N_URL/webhook/run?id=$failed_id" | jq -r .error.step)" "open_mr"
axi_check "the page names the failed step" "$(axi_js "document.body.textContent.includes('The run failed at Open MR.')")" "true"
axi_check "buttons in the panel" "$(axi_js "[...document.querySelectorAll('button')].map((b) => b.textContent.trim()).filter((t) => t === 'Restart' || t === 'Cancel' || t === 'Cancel run').join(',')")" "Restart,Cancel"
axi_shot failed-run
dev_failures '{"clear":true}'
axi_check "Runs count before Restart" "$(axi_js "document.querySelector('[aria-label\$=\" open\"]')?.getAttribute('aria-label') ?? 'none'")" "1 open"
axi_click_text "Restart"
axi_check "Runs count right after Restart, inside the 5 second poll" "$(axi_js "document.querySelector('[aria-label\$=\" open\"]')?.getAttribute('aria-label') ?? 'none'")" "1 open"
axi_wait_for "document.body.textContent.includes('Waiting for your approval of the merge request')" 90
axi_wait_run_state "$failed_id" AWAITING_MR_REVIEW 60
axi_check "Open MR ran twice, plan and implement once" "$(curl -fs "$SFCT_N8N_URL/webhook/run?id=$failed_id" | jq -r '[([.steps[] | select(.step == "open_mr") | .iteration] | join(",")), ([.steps[] | select(.step == "plan")] | length), ([.steps[] | select(.step == "implement")] | length)] | join(" ")')" "1,2 1 1"
axi_shot after-restart
axi_click_text "Approve"
axi_wait_run_state "$failed_id" COMPLETED 90
axi_check "the restarted run completes" "$(axi_run_state "$failed_id")" "COMPLETED"
# A GitLab code host (prepare.sh --codehost gitlab): the merge request row of the Tracker and MR strip follows the pipeline.
# The mock GitLab has no CI of its own, so the pipeline status is set through its admin route.
if [ "$(curl -fs "$SFCT_N8N_URL/webhook/profile" | jq -r .codehost)" = gitlab ]; then
	strip_row() { axi_js "(() => { const l = [...document.querySelectorAll('span.label')].find((s) => s.textContent === 'Merge request'); return l ? [...l.parentElement.children].map((c) => c.textContent.trim()).join(' ') : '' })()"; }
	curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null
	axi_open "$SFCT_VERIFY_WEB_URL/"
	axi_wait_for "document.querySelectorAll('input[name=ticket]').length > 0"
	axi_click 'input[name=ticket][value="2"]'
	axi_click 'input[name=preset][value="100k"]'
	axi_click_text "Start run"
	axi_wait_for "/^\/runs\/[^/]+$/.test(location.pathname)"
	gl_id="$(axi_js 'location.pathname.split("/").pop()')"
	AXI_RUNS+=("$gl_id")
	axi_wait_for "document.body.textContent.includes('Waiting for your approval of the plan')" 90
	axi_click_text "Approve"
	axi_wait_for "document.body.textContent.includes('Waiting for your approval of the merge request')" 120
	axi_wait_run_state "$gl_id" AWAITING_MR_REVIEW 60
	gl_branch="$(curl -fs "$SFCT_N8N_URL/webhook/run?id=$gl_id" | jq -r .mr.branch)"
	axi_check_match "the merge request is on the mock GitLab" "$(curl -fs "$SFCT_N8N_URL/webhook/run?id=$gl_id" | jq -r .gate.mr_url)" '^http://mock-gitlab\.test/mock/sandbox/-/merge_requests/[0-9]+$'
	axi_wait_for "document.body.textContent.includes('Tracker and MR') && document.body.textContent.includes('Merge request')" 30
	axi_check "the strip with no pipeline" "$(strip_row)" "Merge request open in sync"
	axi_shot gitlab-strip-no-checks
	for pair in running:pending success:passing failed:failing; do
		curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/gitlab/merge-request" -H 'Content-Type: application/json' -d "{\"branch\":\"$gl_branch\",\"pipeline\":\"${pair%%:*}\"}" >/dev/null
		axi_click_text "Check now"
		axi_wait_for "document.body.textContent.includes('checks ${pair##*:}')" 20
		axi_check "the strip with a ${pair%%:*} pipeline" "$(strip_row)" "Merge request open · checks ${pair##*:} in sync"
		axi_check "the API agrees" "$(curl -fs "$SFCT_N8N_URL/webhook/run-sync?id=$gl_id" | jq -r .mr.ci)" "${pair##*:}"
		axi_shot "gitlab-strip-checks-${pair##*:}"
	done
fi
axi_check "console errors on the pages visited" "$(chrome-devtools-axi console --type error | grep -c '^msgid=' || true)" "0"
