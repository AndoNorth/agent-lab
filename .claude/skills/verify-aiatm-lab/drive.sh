#!/usr/bin/env bash
# A read-only smoke test of a running lab UI through chrome-devtools-axi: the Start page loads the ticket list, the Group
# and Sprint selectors are there and change the list, the list age line agrees with the list, and the page logs no console errors.
# It never starts a run and never writes to the tracker, so it is safe against a lab on a real JIRA backend.
# Needs AIATM_VERIFY_WEB_URL (the lab web app, for example http://127.0.0.1:21517 through an ssh tunnel).
# Usage: AIATM_VERIFY_WEB_URL=<url> [AIATM_VERIFY_CDP_URL=<devtools url>] drive.sh
source "$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts/env.sh"
source "$AIATM_VERIFY_SKILL_DIR/scripts/axi-lib.sh"
axi_init lab

case "$AIATM_VERIFY_WEB_URL" in
	"http://localhost:$AIATM_VERIFY_WEB_PORT"*) axi_log "FAIL set AIATM_VERIFY_WEB_URL to the lab's web app, not the local default"; exit 2 ;;
esac

# Sets a select the way a person does, so the page's own change handler runs.
axi_select() { # <select id> <value>
	axi_log "STEP select $2 in #$1"
	[ "$(axi_js "(() => { const s = document.getElementById($(axi_str "$1")); if (!s) return false; Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(s, $(axi_str "$2")); s.dispatchEvent(new Event('change', { bubbles: true })); return true })()")" = true ] \
		|| { axi_log "FAIL no select #$1 on the page"; return 1; }
}
tickets() { axi_js "document.querySelectorAll('input[name=ticket]').length"; }

axi_open "$AIATM_VERIFY_WEB_URL/"
# A cold list can take a minute on a real tracker: one search per team.
axi_wait_for "document.querySelectorAll('input[name=ticket]').length > 0" 150
all="$(tickets)"
axi_check "the list age line counts the tickets on the page" "$(axi_js "(document.body.textContent.match(/(\\d+) tickets? ·/) || [])[1] || ''")" "$all"
axi_shot start-list
axi_check "the Ticket view selectors are on the page" "$(axi_js "!!document.getElementById('view-group') && !!document.getElementById('view-sprint')")" "true"

group="$(axi_js "[...document.querySelectorAll('#view-group option')].map((o) => o.value).filter(Boolean)[0] || ''")"
if [ -n "$group" ]; then
	axi_select view-group "$group"
	axi_wait_for "document.querySelectorAll('input[name=ticket]').length <= $all" 150
	axi_wait_for "document.getElementById('view-group').value === $(axi_str "$group")" 10
	axi_shot "group-$group"
	axi_check "one group selected, so no more tickets than all groups" "$([ "$(tickets)" -le "$all" ] && echo true || echo false)" "true"
	axi_select view-group ""
fi

axi_click_refresh() { axi_log "STEP click Refresh"; axi_js "[...document.querySelectorAll('button')].find((b) => b.textContent.trim().toLowerCase() === 'refresh')?.click() ?? false" >/dev/null; }
axi_click_refresh
axi_wait_for "document.body.textContent.includes('read just now')" 150
axi_shot after-refresh
axi_check "console errors on the pages visited" "$(chrome-devtools-axi console --type error | grep -c '^msgid=' || true)" "0"
