import { type Page, expect, test } from "@playwright/test";
import { evidenceFor } from "../verify-aiatm-shared/lib/evidence";
import { cancelOpenRuns, clearFailures, failUntilCleared, profile, resetMock, runList, runSync, runView, setMockGitlabMr, startRun, ticketList } from "../verify-aiatm-shared/lib/product";

test.describe.configure({ mode: "serial" });

// The seeded mock ticket the whole check works on, "Sign webhook payloads", which has a canned patch.
const TICKET_TITLE = /HOOK-102: Sign webhook payloads/;

const problems: string[] = [];
function watch(page: Page): void {
	page.on("console", (message) => {
		if (message.type() === "error") problems.push(`console error: ${message.text()}`);
	});
	page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
	page.on("requestfailed", (request) => {
		if (request.failure()?.errorText !== "net::ERR_ABORTED") problems.push(`request failed: ${request.url()}`);
	});
}

// Polls the product's API, the second view beside the page, until the run is in the state.
async function apiReaches(runId: string, state: string, seconds = 90) {
	await expect.poll(async () => (await runView(runId)).state, { timeout: seconds * 1000, intervals: [1000] }).toBe(state);
	return runView(runId);
}

async function noHorizontalScroll(page: Page): Promise<number> {
	return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

test.beforeAll(async () => {
	await resetMock();
	await cancelOpenRuns();
});
test.afterAll(async () => {
	await clearFailures();
	await cancelOpenRuns();
});

test("Home, Start and the run page: a run from a ticket to a merge request, through both gates", async ({ page }) => {
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	let runId = "";

	await ev.step("Home lists the tickets of the tracker and names the profile", async () => {
		await page.goto("/");
		ev.check("tab title", await page.title(), "Ticket-to-MR agent");
		await expect(page.getByRole("navigation", { name: "Main" }).getByText("Ticket-to-MR")).toBeVisible();
		ev.check("profile pill", await page.getByText("MOCK", { exact: true }).textContent(), "MOCK");
		await expect(page.getByRole("heading", { name: "Pick a ticket" })).toBeVisible();
		const tickets = await ticketList();
		await expect(page.locator("input[name=ticket]")).toHaveCount(tickets.length);
		ev.check("tickets on the page equal the tickets the API lists", await page.locator("input[name=ticket]").count(), tickets.length);
		ev.json("tickets", tickets);
		await ev.shot(page, "home");
	});

	await ev.step("Start stays disabled until a ticket and a budget are chosen", async () => {
		const start = page.getByRole("button", { name: "Start run" });
		ev.check("Start enabled with nothing chosen", await start.isEnabled(), false);
		await expect(page.getByText("Choose a budget to enable Start.")).toBeVisible();
		await page.getByRole("radio", { name: TICKET_TITLE }).check();
		ev.check("Start enabled with a ticket only", await start.isEnabled(), false);
		await page.getByRole("radio", { name: "100k tokens" }).check();
		ev.check("budget split shown", (await page.locator("p").filter({ hasText: "Total 100,000" }).textContent())?.replace(/\s+/g, " ").trim(), "Total 100,000 · Plan 10,000 · Implement 90,000");
		ev.check("Start enabled with both", await start.isEnabled(), true);
		await ev.shot(page, "start-ready");
	});

	await ev.step("Start run opens the run page, which stops at the plan gate", async () => {
		await page.getByRole("button", { name: "Start run" }).click();
		await page.waitForURL(/\/runs\/[^/]+$/);
		runId = new URL(page.url()).pathname.split("/").pop() as string;
		ev.check("run page URL", new URL(page.url()).pathname, `/runs/${runId}`);
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		ev.check("API state at the plan gate", view.state, "AWAITING_PLAN_APPROVAL");
		ev.check("ticket on the API view", view.ticket?.title.match(TICKET_TITLE)?.[0] !== undefined, true);
		await expect(page.getByText("Waiting for approval", { exact: true })).toBeVisible();
		const plan = (await page.locator("pre").first().textContent()) ?? "";
		ev.check("the plan on the page is the plan the API holds", plan.trim(), String((view.gate as { plan_md: string }).plan_md).trim());
		await ev.shot(page, "plan-gate");
	});

	await ev.step("Home shows the open run on its ticket, and the breadcrumb leads back", async () => {
		await page.goto("/");
		const open = page.getByRole("group", { name: "Open runs" });
		await expect(open).toBeVisible();
		const row = open.getByRole("listitem").filter({ hasText: "HOOK-102" });
		await expect(row).toContainText("Waiting on you");
		await expect(row).toContainText("Plan approval");
		ev.check("a ticket with an open run cannot be selected", await page.getByRole("radio", { name: TICKET_TITLE }).count(), 0);
		const openCount = (await runList()).filter((r) => !["COMPLETED", "CANCELLED"].includes(r.state)).length;
		ev.check("Runs tab count equals the open runs of the API", await page.getByLabel(/ open$/).textContent(), String(openCount));
		await ev.shot(page, "home-open-run");
		const wide = page.viewportSize() as { width: number; height: number };
		await page.setViewportSize({ width: 390, height: 800 });
		await expect(row).toContainText("Waiting on you");
		ev.check("narrow home keeps the open run row inside the window", await noHorizontalScroll(page), 0);
		await ev.shot(page, "narrow-home-open-run");
		await page.setViewportSize(wide);
		await row.getByRole("link", { name: "Open run" }).click();
		await expect(page).toHaveURL(new RegExp(`/runs/${runId}$`));
		const crumb = page.getByRole("navigation", { name: "Breadcrumb" });
		await expect(crumb).toContainText(/#\d+$/);
		await crumb.getByRole("link", { name: "Runs" }).click();
		await expect(page).toHaveURL(/\/runs$/);
		await page.goBack();
		await crumb.getByRole("link", { name: "Start" }).click();
		await expect(page.getByRole("heading", { name: "Pick a ticket" })).toBeVisible();
		await page.getByRole("link", { name: "Open run" }).click();
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible();
	});

	await ev.step("Reject asks for a reason, then the run plans again with it", async () => {
		await page.getByRole("button", { name: "Reject" }).click();
		const dialog = page.getByRole("dialog", { name: "Reject the plan" });
		await expect(dialog).toBeVisible();
		const send = dialog.getByRole("button", { name: "Send and re-plan" });
		ev.check("Send enabled before a reason", await send.isEnabled(), false);
		await dialog.getByRole("button", { name: "Too vague" }).click();
		ev.check("the chip fills the reason", await dialog.getByLabel("Feedback").inputValue(), "Too vague");
		await ev.shot(page, "reject-dialog");
		await send.click();
		await expect(dialog).toBeHidden();
		await expect(page.locator("pre").first()).toContainText("Too vague", { timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		ev.check("the new plan quotes the reason, on the API too", String((view.gate as { plan_md: string }).plan_md).includes("Too vague"), true);
		await ev.shot(page, "plan-after-reject");
	});

	await ev.step("Approve moves the run to the merge request gate with the files it changed", async () => {
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 120_000 });
		const view = await apiReaches(runId, "AWAITING_MR_REVIEW", 120);
		const files = (view.gate as { files_changed: { path: string }[] }).files_changed;
		ev.check("files changed on the page equal the API", await page.getByRole("list", { name: "Files changed" }).getByRole("listitem").count(), files.length);
		expect(files.length).toBeGreaterThan(0);
		await expect(page.getByRole("link", { name: "Open the merge request" })).toBeVisible();
		await ev.shot(page, "mr-gate");
	});

	await ev.step("Approve the merge request completes the run", async () => {
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Completed", { exact: true })).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "COMPLETED");
		ev.check("API state", view.state, "COMPLETED");
		ev.check("the result links the merge request", /^https?:\/\//.test(view.result?.mr_url ?? ""), true);
		await expect(page.getByRole("link", { name: "Open the merge request" })).toBeVisible();
		await expect(page.getByText("Tracker and MR")).toBeVisible();
		ev.check("warnings on the Tracker and MR strip", await page.getByRole("list", { name: "Warnings" }).count(), 0);
		ev.json("run-final", view);
		await ev.shot(page, "completed", { fullPage: true });
	});

	await ev.step("The run list shows the run, and its filter finds it", async () => {
		await page.getByRole("link", { name: "Runs", exact: true }).click();
		await expect(page).toHaveURL(/\/runs$/);
		const row = page.getByRole("link").filter({ hasText: runId });
		await expect(row).toBeVisible();
		await expect(row.getByText("Completed")).toBeVisible();
		const api = await runList();
		ev.check("the API lists the run as COMPLETED", api.find((r) => r.run_id === runId)?.state, "COMPLETED");
		await page.getByRole("button", { name: /^Completed/ }).click();
		ev.check("Completed filter pressed", await page.getByRole("button", { name: /^Completed/ }).getAttribute("aria-pressed"), "true");
		await expect(row).toBeVisible();
		await page.getByRole("button", { name: /^Needs you/ }).click();
		await expect(page.getByText("No runs in this state.")).toBeVisible();
		await ev.shot(page, "run-list-filtered");
		await page.getByRole("button", { name: /^All/ }).click();
		await ev.shot(page, "run-list");
	});

	await ev.step("A narrow window keeps the pages inside the window", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		for (const route of ["/", "/runs", `/runs/${runId}`]) {
			await page.goto(route);
			await page.waitForLoadState("networkidle");
			ev.check(`horizontal overflow at 390px on ${route}`, await noHorizontalScroll(page), 0);
		}
		await ev.shot(page, "narrow-run-page");
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});

// Tickets 7 and 8 of the mock are not sim:large, so a run on 7 reaches the merge request on its first implement job.
// `beforeStart` runs once the ticket is chosen, for a failure rule that would also fail the ticket list.
async function startFromHome(page: Page, ticketId: string, beforeStart?: () => Promise<void>): Promise<string> {
	await page.goto("/");
	await page.locator(`input[name=ticket][value="${ticketId}"]`).check();
	await page.getByRole("radio", { name: "100k tokens" }).check();
	await beforeStart?.();
	await page.getByRole("button", { name: "Start run" }).click();
	await page.waitForURL(/\/runs\/[^/]+$/);
	return new URL(page.url()).pathname.split("/").pop() as string;
}

test("A failed run waits for Restart or Cancel: Restart runs the failed step again, Cancel ends the run", async ({ page }) => {
	test.setTimeout(420_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	let runId = "";

	await ev.step("A pull request outage fails the run at Open MR, and the page offers Restart and Cancel", async () => {
		runId = await startFromHome(page, "7");
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 90_000 });
		await failUntilCleared("codehost", "503");
		await page.getByRole("button", { name: "Approve" }).click();
		// The outage outlasts the five attempts of Open MR, which takes about a minute.
		await expect(page.getByText("Restart or cancel the run")).toBeVisible({ timeout: 180_000 });
		const view = await apiReaches(runId, "FAILED");
		ev.check("API error step", view.error?.step, "open_mr");
		await expect(page.getByText("The run failed at Open MR.")).toBeVisible();
		await expect(page.getByText(view.error?.message ?? "no message").first()).toBeVisible();
		ev.check("the failed badge", await page.getByText("Failed", { exact: true }).count() > 0, true);
		ev.check("Restart is the default", await page.getByRole("button", { name: "Restart" }).evaluate((b) => b === document.activeElement), true);
		await expect(page.getByRole("button", { name: "Cancel", exact: true })).toBeVisible();
		ev.check("the header has no second Cancel", await page.getByRole("button", { name: "Cancel run" }).count(), 0);
		ev.json("run-failed", view);
		await ev.shot(page, "failed-run", { fullPage: true });
	});

	await ev.step("A failed run still holds its ticket", async () => {
		const second = await startRun("7", "100k");
		ev.check("a second run for the ticket", `${second.status} ${second.body.error} ${second.body.run_id}`, `409 ticket_busy ${runId}`);
	});

	await ev.step("Restart moves the run on from Open MR with the same plan and job", async () => {
		await clearFailures();
		ev.check("Runs count before Restart", await page.getByLabel(/ open$/).getAttribute("aria-label"), "1 open");
		await page.getByRole("button", { name: "Restart" }).click();
		// Well inside the 5 second poll of the list, so only the action's own refresh can explain it.
		ev.check("Runs count right after Restart", await page.getByLabel(/ open$/).getAttribute("aria-label", { timeout: 2_000 }), "1 open");
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_MR_REVIEW");
		const rows = (step: string) => view.steps.filter((r) => r.step === step);
		ev.check("Open MR ran twice", rows("open_mr").map((r) => `${r.iteration} ${r.status}`).join(", "), "1 failed, 2 done");
		ev.check("plan ran once", rows("plan").length, 1);
		ev.check("implement ran once", rows("implement").length, 1);
		ev.check("one merge request", (view.mr?.id ?? "").length > 0, true);
		await expect(page.getByText("The run failed at Open MR.")).toHaveCount(0);
		await ev.shot(page, "after-restart");
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Completed", { exact: true })).toBeVisible({ timeout: 90_000 });
		ev.check("API state", (await apiReaches(runId, "COMPLETED")).state, "COMPLETED");
	});

	await ev.step("Cancel ends a failed run and frees its ticket", async () => {
		const problemsBefore = problems.length;
		const cancelled = await startFromHome(page, "8", () => failUntilCleared("tracker", "503"));
		await expect(page.getByText("Restart or cancel the run")).toBeVisible({ timeout: 180_000 });
		ev.check("API step", (await apiReaches(cancelled, "FAILED")).error?.step, "fetch_ticket");
		await clearFailures();
		await expect(page.getByLabel(/ open$/)).toHaveAttribute("aria-label", "1 open");
		await page.getByRole("button", { name: "Cancel", exact: true }).click();
		// Well inside the 5 second poll of the list, so only the action's own refresh can explain it.
		await expect(page.getByLabel(/ open$/)).toHaveCount(0, { timeout: 2_000 });
		await expect(page.getByText("Cancelled", { exact: true })).toBeVisible({ timeout: 60_000 });
		ev.check("API state", (await apiReaches(cancelled, "CANCELLED")).state, "CANCELLED");
		await expect(page.getByRole("button", { name: "Restart" })).toHaveCount(0);
		await ev.shot(page, "failed-then-cancelled");
		// Start refreshes the ticket list behind the run page, and the tracker outage answers it with a 503 the browser logs. That is the outage, not a fault of the page.
		const outage = /^console error: Failed to load resource: the server responded with a status of 503/;
		problems.splice(problemsBefore, problems.length - problemsBefore, ...problems.slice(problemsBefore).filter((p) => !outage.test(p)));
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});

// Needs the GitLab code host: `run.sh web playwright -- --codehost gitlab`. The mock GitLab has no CI of its own, so the
// pipeline status is set through its admin route, which is what a real project's pipeline does by itself.
test("The Tracker and MR strip shows the GitLab merge request's state and its checks", async ({ page }) => {
	test.setTimeout(240_000);
	test.skip((await profile()).codehost !== "gitlab", "the stack's code host is not gitlab: run.sh web playwright -- --codehost gitlab");
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	let runId = "";
	let branch = "";
	// The row of the strip that names the merge request: its link, its checks and whether it is in sync.
	const row = page.locator("div", { has: page.locator("span.label", { hasText: "Merge request" }) }).last();

	await ev.step("A run reaches the merge request gate, and its merge request is on GitLab", async () => {
		runId = await startFromHome(page, "2");
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 90_000 });
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 120_000 });
		const view = await apiReaches(runId, "AWAITING_MR_REVIEW", 120);
		branch = view.mr?.branch ?? "";
		ev.check("the merge request link is the mock GitLab's", (view.gate as { mr_url: string }).mr_url.startsWith("http://mock-gitlab.test/mock/sandbox/-/merge_requests/"), true);
		ev.json("run-at-mr-gate", view);
	});

	await ev.step("With no pipeline the strip shows the merge request open and in sync, and no checks", async () => {
		await expect(page.getByText("Tracker and MR")).toBeVisible();
		await expect(row).toContainText("in sync");
		ev.check("the merge request state on the strip", (await row.locator("a").textContent())?.trim(), "open");
		ev.check("no checks on the strip", (await row.textContent())?.includes("checks"), false);
		ev.check("no ci on the API", (await runSync(runId)).mr?.ci, undefined);
		await ev.shot(page, "gitlab-strip-no-checks");
	});

	// A GitLab pipeline status, and the word the strip shows for it.
	for (const [pipeline, checks] of [["running", "pending"], ["success", "passing"], ["failed", "failing"]] as const) {
		await ev.step(`A ${pipeline} pipeline shows as checks ${checks}`, async () => {
			await setMockGitlabMr(branch, { pipeline });
			await page.getByRole("button", { name: "Check now" }).click();
			await expect(row).toContainText(`checks ${checks}`);
			await expect(row).toContainText("in sync");
			ev.check("ci on the API", (await runSync(runId)).mr?.ci, checks);
			await ev.shot(page, `gitlab-strip-checks-${checks}`);
		});
	}

	await ev.step("A project with no pipeline again shows no checks", async () => {
		await setMockGitlabMr(branch, { pipeline: null });
		await page.getByRole("button", { name: "Check now" }).click();
		await expect(row).not.toContainText("checks");
		ev.check("no ci on the API", (await runSync(runId)).mr?.ci, undefined);
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});
