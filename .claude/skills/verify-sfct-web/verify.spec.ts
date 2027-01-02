import { type Locator, type Page, expect, test } from "@playwright/test";
import { formatWait } from "../../../web/src/lib/metricsView";
import { STEP_LABELS } from "../../../web/src/lib/steps";
import type { Step } from "../../../web/src/lib/types";
import { evidenceFor } from "../verify-sfct-shared/lib/evidence";
import { actOnRun, cancelOpenRuns, clearFailures, failUntilCleared, makeMockIssue, profile, resetMock, runArtifacts, runList, metricsGroup, runMetrics, runPeakByRun, runSync, runView, whileSampling, setMockGitlabMr, startRun, targetList, ticketList } from "../verify-sfct-shared/lib/product";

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
	let last: Awaited<ReturnType<typeof runView>> | undefined;
	// The API answers 503 while Temporal cannot be reached for a moment, as it can around a cancel; that is not a state yet.
	// The view that reached the state is the one returned, so no second read can meet the same 503.
	await expect
		.poll(
			async () => {
				try {
					last = await runView(runId);
					return last.state;
				} catch (err) {
					if (/answered 503$/.test((err as Error).message)) return "unreachable";
					throw err;
				}
			},
			{ timeout: seconds * 1000, intervals: [1000] },
		)
		.toBe(state);
	return last as Awaited<ReturnType<typeof runView>>;
}

async function noHorizontalScroll(page: Page): Promise<number> {
	return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

// The JIRA tracker is read-only and keys its tickets by JIRA key, so it has its own journey: the mock journeys below run
// on the mock tracker, and the read-only one runs on `run.sh web both -- --tracker jira`.
let readOnlyTracker = false;

test.beforeAll(async () => {
	readOnlyTracker = (await profile()).tracker === "jira";
	await resetMock();
	await cancelOpenRuns();
});
test.afterAll(async () => {
	await clearFailures();
	await cancelOpenRuns();
});

test("Home, Start and the run page: a run from a ticket to a merge request, through both gates", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	let runId = "";

	await ev.step("Home lists the tickets of the tracker and names the profile", async () => {
		await page.goto("/");
		ev.check("tab title", await page.title(), "agent-lab");
		await expect(page.getByRole("navigation", { name: "Main" }).getByText("agent-lab")).toBeVisible();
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
		ev.check("budget split shown", (await page.locator("p").filter({ hasText: "Total 100,000" }).textContent())?.replace(/\s+/g, " ").trim(), "Total 100,000 · Plan 30,000 · Implement 70,000");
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
		await expect(page.getByText(/^Agent worked /)).toBeVisible();
		await expect(page.getByText(/^Waited on a person /)).toBeVisible();
		ev.check("warnings on the Tracker and MR strip", await page.getByRole("list", { name: "Warnings" }).count(), 0);
		const waited = page.getByTestId("breakdown-time-waiting");
		await expect(page.getByRole("heading", { name: "Where the time and tokens went" })).toBeVisible();
		const headerWaited = (await page.getByText(/^Waited on a person /).textContent()) ?? "";
		ev.check("the time bar's waiting part equals the header's Waited on a person", ((await waited.textContent()) ?? "").replace(/^Hatched: w/, "W"), headerWaited);
		const byStep = new Map<string, number>();
		for (const r of view.steps as { step: string; tokens: number }[]) byStep.set(r.step, (byStep.get(r.step) ?? 0) + r.tokens);
		const [biggest] = [...byStep].sort((x, y) => y[1] - x[1])[0];
		ev.check("the tokens bar names the largest step of the API's rows", ((await page.getByTestId("breakdown-tokens-largest").textContent()) ?? "").startsWith(`${STEP_LABELS[biggest as Step]} took `), true);
		ev.json("run-final", view);
		await ev.shot(page, "completed", { fullPage: true });
	});

	await ev.step("The run page shows the run's CPU and memory peak once the sampler reports a process working in its folder", async () => {
		await page.reload();
		await expect(page.getByTestId("breakdown-time-largest")).toBeVisible();
		ev.check("no peak line while no sample names the run", await page.getByTestId("breakdown-peak").count(), 0);
		ev.check("the API's resource_peak is null without samples", (await runMetrics(runId)).resource_peak, null);
		await whileSampling(runId, async () => {
			await expect.poll(async () => (await runMetrics(runId)).resource_peak !== null, { timeout: 60_000, intervals: [1000] }).toBe(true);
			const api = await runMetrics(runId);
			ev.json("run-metrics-with-peak", api);
			ev.check("the sampler is online on the run metrics", api.sampler, "online");
			ev.check("the process is sampled by its folder", api.resource_peak?.methods, ["workdir"]);
			// A read of each with no sample landing between them: the sampler keeps reporting, so retry until they are consecutive.
			const same = { run: api.resource_peak, byRun: await runPeakByRun(runId) };
			await expect
				.poll(async () => {
					const before = (await runMetrics(runId)).resource_peak;
					const byRun = await runPeakByRun(runId);
					const later = (await runMetrics(runId)).resource_peak;
					same.run = before;
					same.byRun = byRun;
					return before?.cpu_pct.value === later?.cpu_pct.value && before?.mem_bytes.value === later?.mem_bytes.value;
				}, { timeout: 30_000, intervals: [500] })
				.toBe(true);
			ev.check("the run metrics peak equals /metrics/resources?by=run for the run", { cpu_pct: same.run?.cpu_pct.value, mem_bytes: same.run?.mem_bytes.value }, same.byRun);
			await page.reload();
			const peak = page.getByTestId("breakdown-peak");
			await expect(peak).toBeVisible();
			const text = (await peak.textContent()) ?? "";
			ev.check("the peak line names the sampling method", text.includes("Sampled by workdir"), true);
			expect(api.resource_peak?.cpu_pct.value).toBeGreaterThan(0);
			// The sampler keeps reporting, so the peak can rise between reads: the page's value lies between the API's read
			// before the reload and its read after it, both monotone.
			const after = await runMetrics(runId);
			const cpu = Number(/([\d.]+)% CPU/.exec(text)?.[1]);
			const mib = Number(/([\d.]+) MiB/.exec(text)?.[1]);
			const within = (shown: number, lo: number, hi: number, tol: number): boolean => shown >= lo - tol && shown <= hi + tol;
			ev.check("the CPU on the page lies between the API's peak before and after", within(cpu, api.resource_peak?.cpu_pct.value ?? NaN, after.resource_peak?.cpu_pct.value ?? NaN, 0.05), true);
			ev.check("the memory on the page lies between the API's mem_bytes before and after, in MiB", within(mib, (api.resource_peak?.mem_bytes.value ?? NaN) / 1024 ** 2, (after.resource_peak?.mem_bytes.value ?? NaN) / 1024 ** 2, 0.05), true);
			await ev.shot(page, "run-peak", { fullPage: true });
		});
	});

	await ev.step("The run list shows the run, and its filter finds it", async () => {
		await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Runs", exact: true }).click();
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

test("The board: a run on HOOK-102 moves through Running, Waiting on you, Review and Done, and the header counts what waits", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(300_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	let runId = "";
	const column = (name: string) => page.getByRole("region", { name, exact: true });
	// Earlier journeys left ended HOOK-102 runs in Done, so this run's card is found by its run page link.
	const card = (name: string) => column(name).locator(`a[href="/runs/${runId}"]`);

	await ev.step("Ready lists the issue, and a run held in its first step is a card in Running", async () => {
		await page.goto("/board");
		await expect(page.getByRole("heading", { name: "Board", exact: true })).toBeVisible();
		for (const name of ["Ready", "Running", "Waiting on you", "Review", "Done"]) await expect(column(name)).toBeVisible();
		await expect(column("Ready").getByText("HOOK-102")).toBeVisible();
		await ev.shot(page, "board-ready");
		// A model outage keeps the run retrying its plan step, which is a Running card, long enough to look at it.
		await failUntilCleared("llm", "503");
		const hook = (await ticketList()).find((t) => t.title.startsWith("HOOK-102:"));
		const started = await startRun(hook?.id as string, "100k");
		runId = started.body.run_id as string;
		ev.check("the run started", `${started.status} ${started.body.error ?? ""}`, "202 ");
		await expect(card("Running")).toBeVisible({ timeout: 30_000 });
		ev.check("the issue left Ready", await column("Ready").getByText("HOOK-102").count(), 0);
		ev.check("API state", (await runView(runId)).state, "RUNNING");
		await expect(card("Running")).toContainText("At Plan");
		await ev.shot(page, "board-running");
	});

	await ev.step("At the plan gate the card is in Waiting on you, counted on the Board item, with its wait from the step's start", async () => {
		await clearFailures();
		await expect(card("Waiting on you")).toBeVisible({ timeout: 180_000 });
		const view = await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		const row = (await runList()).find((r) => r.run_id === runId);
		const current = view.steps.filter((s) => s.step === view.current_step).pop() as { started_at?: string };
		ev.check("the run list carries the current step's started_at", row?.step_started_at, current.started_at);
		await expect(card("Waiting on you")).toContainText("At Approve plan");
		await expect(card("Waiting on you")).toContainText(/In column (just now|\d+ min)/);
		ev.check("Board item count", await page.getByRole("navigation", { name: "Main" }).getByLabel(/ waiting on you$/).getAttribute("aria-label"), "1 waiting on you");
		ev.json("run-at-plan-gate", row);
		await ev.shot(page, "board-waiting");
	});

	await ev.step("Approving the plan on the run page moves the card to Review", async () => {
		await card("Waiting on you").click();
		await expect(page).toHaveURL(new RegExp(`/runs/${runId}$`));
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 120_000 });
		await apiReaches(runId, "AWAITING_MR_REVIEW", 120);
		await page.getByRole("link", { name: "Board", exact: true }).click();
		await expect(card("Review")).toBeVisible({ timeout: 30_000 });
		ev.check("the card left Waiting on you", await card("Waiting on you").count(), 0);
		await ev.shot(page, "board-review");
	});

	await ev.step("Approving the merge request moves the card to Done with its outcome", async () => {
		await card("Review").click();
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Completed", { exact: true })).toBeVisible({ timeout: 90_000 });
		await apiReaches(runId, "COMPLETED");
		await page.getByRole("link", { name: "Board", exact: true }).click();
		await expect(card("Done")).toBeVisible({ timeout: 30_000 });
		await expect(card("Done")).toContainText("Completed");
		ev.check("no Board count once nothing waits", await page.getByRole("navigation", { name: "Main" }).getByLabel(/ waiting on you$/).count(), 0);
		await page.getByLabel("Show done from the last").selectOption("24h");
		await expect(card("Done")).toBeVisible();
		await ev.shot(page, "board-done");
	});

	await ev.step("A narrow window keeps the board inside the window", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		await page.goto("/board");
		await expect(card("Done")).toBeVisible();
		ev.check("horizontal overflow at 390px on /board", await noHorizontalScroll(page), 0);
		await ev.shot(page, "narrow-board");
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});

// A colour token as the page resolves it in its current theme, in the rgb() form getComputedStyle reports.
async function tokenColour(page: Page, token: string): Promise<string> {
	return page.evaluate((name) => {
		const probe = document.createElement("span");
		probe.style.color = `var(${name})`;
		document.body.append(probe);
		const colour = getComputedStyle(probe).color;
		probe.remove();
		return colour;
	}, token);
}

async function borderColour(locator: Locator): Promise<string> {
	return locator.evaluate((element) => getComputedStyle(element).borderTopColor);
}

// The app's default border colour outside a cascade layer would beat every Tailwind border colour utility, and each
// coloured border would draw the default grey. This test holds both sides: a utility's colour wins, and a border with
// no colour class keeps the default.
test("Border colours: a chosen ticket row is outlined in the primary colour, and a board card with a plain border keeps the default", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();

	await ev.step("The chosen ticket's row on the Start page draws its border in the primary colour", async () => {
		await page.goto("/");
		const radio = page.getByRole("radio", { name: TICKET_TITLE });
		await radio.check();
		const row = page.locator("label").filter({ has: radio });
		ev.check("the chosen row's border is the primary colour", await borderColour(row), await tokenColour(page, "--pri"));
		await ev.shot(page, "border-chosen-row");
	});

	await ev.step("A Ready card on the board keeps the default border colour", async () => {
		await page.goto("/board");
		const readyCard = page.getByRole("region", { name: "Ready", exact: true }).locator("li").first();
		await expect(readyCard).toBeVisible();
		ev.check("a Ready card's border is the default border colour", await borderColour(readyCard), await tokenColour(page, "--bd"));
		await ev.shot(page, "border-board-ready");
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});

test("The board actions: Start from a card, approve the plan from a peek, a stale card is refused, Cancel lands in Done", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(420_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	let runId = "";
	const column = (name: string) => page.getByRole("region", { name, exact: true });
	const card = (name: string) => column(name).locator(`a[href="/runs/${runId}"]`).locator("xpath=ancestor::li");
	// The mock tracker keys HOOK-102 as issue #2, and a card's buttons are named by that key. A refused action is the 409 the engine answers, so the list on the board is allowed to trail the run for it.
	const staleMessage = /^That action no longer applies \(the run is [a-z ]+\)\. The page is refreshing\.$/;

	await ev.step("Start on a Ready card opens a panel with no preset chosen, then a chosen preset starts the run", async () => {
		await page.goto("/board");
		await expect(column("Ready").getByText("HOOK-102")).toBeVisible();
		// An earlier run of the same issue, so the panel has its mark and warning to show.
		const hook = (await ticketList()).find((t) => t.title.startsWith("HOOK-102:"));
		const first = await startRun(hook?.id as string, "100k");
		await apiReaches(first.body.run_id as string, "AWAITING_PLAN_APPROVAL", 180);
		await actOnRun(first.body.run_id as string, "cancel");
		await apiReaches(first.body.run_id as string, "CANCELLED");
		await page.reload();
		await column("Ready").getByRole("button", { name: "Start #2" }).click();
		const panel = page.getByRole("dialog", { name: "Start #2" });
		await expect(panel).toBeVisible();
		ev.check("presets checked when the panel opens", await panel.getByRole("radio", { checked: true }).count(), 0);
		await expect(panel.getByRole("button", { name: "Start run" })).toBeDisabled();
		await expect(panel.getByText("run before")).toBeVisible();
		await expect(panel.getByRole("alert", { name: "Start warning" })).toContainText(/Already run \d+ times?/);
		await expect(panel.getByRole("link", { name: "Other options on the Start page" })).toBeVisible();
		await ev.shot(page, "board-start-panel");
		await failUntilCleared("llm", "503");
		await panel.getByRole("radio", { name: "100k tokens" }).check();
		await panel.getByRole("button", { name: "Start run" }).click();
		await expect(page.getByRole("dialog")).toHaveCount(0);
		await expect.poll(async () => (await runList()).filter((r) => r.state === "RUNNING").length, { timeout: 30_000 }).toBe(1);
		runId = (await runList()).find((r) => r.state === "RUNNING")?.run_id as string;
		await expect(card("Running")).toBeVisible({ timeout: 30_000 });
	});

	await ev.step("At the plan gate the peek shows the plan and a focused Approve, and opening it approves nothing", async () => {
		await clearFailures();
		await expect(card("Waiting on you")).toBeVisible({ timeout: 180_000 });
		await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		await card("Waiting on you").locator("xpath=..").getByRole("button", { name: "Approve #2" }).click();
		const peek = page.getByRole("dialog", { name: "Review the plan of #2" });
		await expect(peek).toBeVisible();
		await expect(peek.getByText(/Confidence \d+%/)).toBeVisible();
		await expect(peek.getByRole("button", { name: "Approve", exact: true })).toBeFocused();
		ev.check("API state with the peek open", (await runView(runId)).state, "AWAITING_PLAN_APPROVAL");
		await ev.shot(page, "board-plan-peek");
	});

	await ev.step("Approve in the peek moves the run on, and the API reports the state the card then shows", async () => {
		await page.getByRole("dialog").getByRole("button", { name: "Approve", exact: true }).click();
		await expect(page.getByRole("dialog")).toHaveCount(0);
		const view = await apiReaches(runId, "AWAITING_MR_REVIEW", 120);
		await expect(card("Review")).toBeVisible({ timeout: 30_000 });
		ev.check("API state after Approve", view.state, "AWAITING_MR_REVIEW");
		ev.check("the card's column", await column("Review").locator(`a[href="/runs/${runId}"]`).count(), 1);
		await ev.shot(page, "board-after-approve");
	});

	await ev.step("A stale card is refused with the 409 message and the board refreshes", async () => {
		// Open the merge request peek, then approve the run behind it: the engine refuses the second approval.
		await card("Review").locator("xpath=..").getByRole("button", { name: "Approve #2" }).click();
		const peek = page.getByRole("dialog", { name: "Review the merge request of #2" });
		await expect(peek).toBeVisible();
		await expect(peek.getByRole("button", { name: "Approve", exact: true })).toBeEnabled();
		const behind = await actOnRun(runId, "approve_mr");
		ev.check("the approval behind the peek", behind.status, 202);
		await apiReaches(runId, "COMPLETED");
		await peek.getByRole("button", { name: "Approve", exact: true }).click();
		await expect(peek.getByRole("alert")).toHaveText(staleMessage);
		await ev.shot(page, "board-409");
		await peek.getByRole("button", { name: "Close" }).click();
		await expect(column("Done").locator(`a[href="/runs/${runId}"]`)).toBeVisible({ timeout: 30_000 });
		ev.check("the refused card's notice is kept after it moved", await page.getByRole("alert").filter({ hasText: staleMessage }).count(), 1);
	});

	await ev.step("Cancel from a Running card asks once and lands the run in Done as Cancelled", async () => {
		// HOOK-102 is done by now, so the cancelled run is on HOOK-101. A model outage holds it in Running long enough to press Cancel.
		await failUntilCleared("llm", "503");
		const hook = (await ticketList()).find((t) => t.title.startsWith("HOOK-101:"));
		const second = await startRun(hook?.id as string, "100k");
		ev.check("the second run started", `${second.status} ${second.body.error ?? ""}`, "202 ");
		runId = second.body.run_id as string;
		await expect(card("Running")).toBeVisible({ timeout: 30_000 });
		const item = card("Running");
		await item.getByRole("button", { name: "Cancel #1" }).click();
		ev.check("API state before the confirm", (await runView(runId)).state, "RUNNING");
		await item.getByRole("button", { name: "Yes, cancel it" }).click();
		await apiReaches(runId, "CANCELLED");
		await expect(card("Done")).toContainText("Cancelled", { timeout: 30_000 });
		await clearFailures();
		await ev.shot(page, "board-cancelled");
	});

	// The refused approval is the 409 this journey makes on purpose. `problems` is shared by every journey, so the
	// expected entry is taken out before the later journeys read it.
	const refusals = problems.filter((p) => /status of 409/.test(p));
	ev.check("the one refused approval is the only console error", refusals.length, 1);
	for (const refusal of refusals) problems.splice(problems.indexOf(refusal), 1);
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

test("The flow strip and /resources: the tiles and blocks equal the metrics API, and the share tiles say the host has not reported while no sampler runs", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(180_000);
	const ev = evidenceFor(test.info());
	watch(page);
	const strip = page.getByRole("navigation", { name: "Flow strip" });
	const pct = (v: number | null): string => (v === null ? "No data" : `${Math.round(v * 100)}%`);
	const usd = (v: number | null): string => (v === null ? "No data" : `$${v.toFixed(2)}`);
	const tileValue = (name: string) => strip.getByRole("link", { name }).locator("span").nth(1);

	await ev.step("The board's strip shows the in-flight split and first-pass success of group=flow and group=summary", async () => {
		const [flow, summary] = await Promise.all([metricsGroup("flow", "24h"), metricsGroup("summary", "24h")]);
		ev.json("metrics-flow-24h", flow);
		ev.json("metrics-summary-24h", summary);
		await page.goto("/board");
		await expect(strip).toBeVisible();
		const split = flow.runs_in_flight;
		await expect(strip.getByRole("link", { name: "Runs in flight" })).toContainText(`${split.running.value + split.unknown.value} running, ${split.waiting_on_you.value} waiting on you, ${split.in_review.value} in review`);
		ev.check("runs in flight on the tile equal group=summary", await tileValue("Runs in flight").textContent(), String(summary.flow.runs_in_flight.value));
		ev.check("first-pass success on the tile equals group=summary", await tileValue("First-pass success").textContent(), pct(summary.flow.first_pass_success.value));
		for (const name of ["Runs in flight", "First-pass success", "Factory CPU and memory share", "Claude share"]) {
			ev.check(`the ${name} tile links to /resources`, await strip.getByRole("link", { name }).getAttribute("href"), "/resources");
		}
	});

	await ev.step("With no sampler reporting, the two share tiles say the host has not reported and the flow tiles stay", async () => {
		// A sampler an earlier journey ran reads as offline a minute after its last report.
		await expect.poll(async () => (await metricsGroup("resources", "24h")).sampler, { timeout: 90_000, intervals: [2000] }).toBe("offline");
		await page.goto("/board");
		await expect(strip.getByText("The host has not reported")).toHaveCount(2);
		ev.check("share tiles on the board that name the host as not reporting", await strip.getByText("The host has not reported").count(), 2);
		await expect(strip.getByRole("link", { name: "Runs in flight" })).toContainText("running");
		await expect(strip.getByRole("link", { name: "First-pass success" })).toBeVisible();
		await ev.shot(page, "flow-strip-offline");
	});

	await ev.step("A tile opens /resources, whose Resources item is in the header", async () => {
		await strip.getByRole("link", { name: "First-pass success" }).click();
		await expect(page).toHaveURL(/\/resources$/);
		await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Resources" })).toBeVisible();
		await expect(page.getByRole("heading", { name: "Resources", exact: true })).toBeVisible();
		const options = await page.getByRole("combobox", { name: "Window" }).locator("option").allTextContents();
		ev.check("the window selector offers the five windows", options, ["1 hour", "24 hours", "7 days", "30 days", "90 days"]);
	});

	for (const [window, label] of [["24h", "24 hours"], ["30d", "30 days"]] as const) {
		await ev.step(`The flow and cost blocks of ${label} equal group=flow and group=cost`, async () => {
			await page.getByRole("combobox", { name: "Window" }).selectOption(window);
			const [flow, cost] = await Promise.all([metricsGroup("flow", window), metricsGroup("cost", window)]);
			ev.json(`metrics-flow-${window}`, flow);
			ev.json(`metrics-cost-${window}`, cost);
			const block = page.getByRole("region", { name: "Flow", exact: true });
			const tileOf = (label: string) => block.locator("div", { has: page.getByText(label, { exact: true }) }).last();
			const split = flow.runs_in_flight;
			await expect(tileOf("Runs in flight")).toContainText(`${split.total.value}`);
			await expect(tileOf("Runs in flight")).toContainText(`${split.running.value + split.unknown.value} running, ${split.waiting_on_you.value} waiting on you, ${split.in_review.value} in review`);
			await expect(tileOf("First-pass success")).toContainText(pct(flow.first_pass_success.value));
			await expect(tileOf("Send-backs per run")).toContainText(flow.send_backs.per_run.value === null ? "No data" : flow.send_backs.per_run.value.toFixed(2));
			const perPr = cost.cost_per_merged_pr;
			const perPrTile = tileOf("Cost per merged PR");
			await expect(perPrTile).toContainText(usd(perPr.value));
			if (perPr.value === null) await expect(perPrTile).toContainText("No run merged in the window");
			else await expect(perPrTile).toContainText(`${perPr.merged_prs} merged`);
			const gates = (flow.gate_waits as { step: string; p50_ms: { value: number | null }; p90_ms: { value: number | null } }[]).filter((g) => g.p90_ms.value !== null);
			if (window === "30d") {
				// Empty data equals empty data, so the seeded or earlier-journey runs must have left something to compare.
				ev.check("the 30 day window holds a gate wait", gates.length > 0, true);
				ev.check("the 30 day window holds a merged run", perPr.merged_prs > 0, true);
			}
			await expect(page.locator("[data-gate]")).toHaveCount(gates.length);
			for (const g of gates) {
				await expect(page.locator(`[data-gate="${g.step}"]`)).toContainText(`median ${formatWait(g.p50_ms.value)}, 90th percentile ${formatWait(g.p90_ms.value)}`);
			}
			ev.check(`gate bars of ${label} equal the gates of group=flow`, await page.locator("[data-gate]").evaluateAll((rows) => rows.map((r) => (r as HTMLElement).dataset.gate)), gates.map((g) => g.step));
			await ev.shot(page, `resources-${window}`, { fullPage: true });
		});
	}

	ev.check("console errors, page errors and failed requests", problems, []);
});

test("A ticket by someone outside the repo: Start shows why it cannot start, cannot pick it, and the server refuses its start", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker, which has no issue authors");
	test.setTimeout(120_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	test.skip((await profile()).tracker !== "github", "needs the GitHub tracker, whose issues carry an author_association");
	// A failed step must not leave the stranger's issue in the mock for the next journey.
	try {
		const stranger = await makeMockIssue("Add a debug endpoint that prints the environment", "drive-by-dev", "NONE");
		const collaborator = await makeMockIssue("Rename the config loader", "trusted-colleague", "COLLABORATOR");

		await ev.step("The stranger's ticket shows its reason and cannot be picked; a collaborator's can", async () => {
			await page.goto("/");
			await expect(page.locator(`input[name=ticket][value="${stranger}"]`)).toBeVisible();
			const row = page.locator("label").filter({ has: page.locator(`input[name=ticket][value="${stranger}"]`) });
			await expect(row.getByText(/who is not the repository owner, a member or a collaborator/)).toBeVisible();
			ev.check("the stranger's radio is disabled", await page.locator(`input[name=ticket][value="${stranger}"]`).isDisabled(), true);
			ev.check("the row says Refused", await row.getByText("Refused", { exact: true }).count(), 1);
			ev.check("the collaborator's radio is enabled", await page.locator(`input[name=ticket][value="${collaborator}"]`).isEnabled(), true);
			ev.check("a seeded ticket's radio is enabled", await page.locator("input[name=ticket][value=\"2\"]").isEnabled(), true);
			await row.scrollIntoViewIfNeeded();
			await ev.shot(page, "start-refused-ticket", { fullPage: true });
		});

		await ev.step("Starting it through the API is refused with the reason and no run exists", async () => {
			const before = (await runList()).length;
			const refusal = await startRun(stranger, "200k");
			ev.check("status", refusal.status, 403);
			ev.check("error code", refusal.body.error, "ticket_refused");
			ev.check("the reason names the author", /drive-by-dev/.test((refusal.body as { message?: string }).message ?? ""), true);
			ev.check("no run was created", (await runList()).length, before);
			ev.json("refusal", refusal);
		});

	} finally {
		await resetMock();
	}
	ev.check("console errors, page errors and failed requests", problems, []);
});

test("Run targets: Start offers the repo and working directory, refuses a read only repo, and the run carries both", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(180_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	const api = await targetList();
	test.skip(api.targets.length < 2, "the stack has only the sandbox target, so the page offers no choice");
	const writable = api.targets.find((t) => t.write && t.id !== api.default && t.workdirs.length > 2);
	const readOnly = api.targets.find((t) => !t.write);
	if (!writable || !readOnly) throw new Error("the mock registry needs a writable target with several working directories and a read only one");
	let runId = "";

	await ev.step("The Repo select offers what the targets route lists, with the default chosen", async () => {
		await page.goto("/");
		const repo = page.getByLabel("Repo");
		await expect(repo).toBeVisible();
		ev.json("targets", api);
		ev.check("Repo options equal the API targets", await repo.locator("option").allTextContents(), api.targets.map((t) => (t.write ? t.name : `${t.name} (read only)`)));
		ev.check("the default target is chosen", await repo.inputValue(), api.default);
		await ev.shot(page, "targets-default");
	});

	await ev.step("The working directory select follows the repo, and goes back to the whole repo when the repo changes", async () => {
		await page.getByLabel("Repo").selectOption(writable.id);
		const dir = page.getByLabel("Working directory");
		ev.check("working directory options equal the API", await dir.locator("option").evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value)), writable.workdirs);
		ev.check("working directory is enabled when there is a choice", await dir.isEnabled(), true);
		await dir.selectOption("src");
		await page.getByLabel("Repo").selectOption(api.default);
		ev.check("the working directory is back to the whole repo", await dir.inputValue(), ".");
		ev.check("a target with one directory leaves the select disabled", await dir.isEnabled(), false);
	});

	await ev.step("A read only repo cannot be started", async () => {
		await page.getByRole("radio", { name: TICKET_TITLE }).check();
		await page.getByRole("radio", { name: "100k tokens" }).check();
		const start = page.getByRole("button", { name: "Start run" });
		ev.check("Start is enabled on the default repo", await start.isEnabled(), true);
		await page.getByLabel("Repo").selectOption(readOnly.id);
		await expect(page.getByText("A run cannot change this repo yet.")).toBeVisible();
		ev.check("Start is disabled on a read only repo", await start.isEnabled(), false);
		await ev.shot(page, "targets-read-only");
	});

	await ev.step("Start sends the repo and working directory, and the run reaches the plan gate", async () => {
		await page.getByLabel("Repo").selectOption(writable.id);
		await page.getByLabel("Working directory").selectOption(".");
		await ev.shot(page, "targets-ready");
		const sent = page.waitForRequest((r) => r.method() === "POST" && /\/webhook\/runs$/.test(r.url()));
		await page.getByRole("button", { name: "Start run" }).click();
		const body = (await sent).postDataJSON() as { target?: string; workdir?: string };
		ev.check("the start request names the repo", body.target, writable.id);
		ev.check("the start request names the working directory", body.workdir, ".");
		await page.waitForURL(/\/runs\/[^/]+$/);
		runId = new URL(page.url()).pathname.split("/").pop() as string;
		const view = await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		ev.check("API state at the plan gate", view.state, "AWAITING_PLAN_APPROVAL");
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 90_000 });
		ev.check("no horizontal scroll", await noHorizontalScroll(page), 0);
		await ev.shot(page, "targets-plan-gate");
	});

	await ev.step("The Start page stays inside a narrow window", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		await page.goto("/");
		await expect(page.locator("input[name=ticket]").first()).toBeVisible();
		await page.getByLabel("Repo").selectOption(writable.id);
		ev.check("narrow Start page has no horizontal scroll", await noHorizontalScroll(page), 0);
		await ev.shot(page, "targets-narrow");
	});

	await cancelOpenRuns();
	ev.check("console errors, page errors and failed requests", problems, []);
});

test("Run pipelines: Start offers the pipelines the workspace defines, and the chosen one starts the run", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	const api = await targetList();
	test.skip((api.pipelines ?? []).length < 2, "the stack offers one pipeline, so the page offers no choice");
	const shaped = (api.pipelines ?? []).find((p) => p.id === "shaped");
	if (!shaped) throw new Error("the workspace template needs a shaped pipeline");
	let runId = "";

	await ev.step("The Pipeline select lists what the targets route offers, with the default chosen", async () => {
		await page.goto("/");
		const select = page.getByLabel("Pipeline");
		await expect(select).toBeVisible();
		ev.json("pipelines", api);
		ev.check("Pipeline options equal the API pipelines", await select.locator("option").allTextContents(), (api.pipelines ?? []).map((p) => p.name));
		ev.check("the default pipeline is chosen", await select.inputValue(), api.default_pipeline);
		await ev.shot(page, "pipelines-default");
	});

	await ev.step("Choosing the shaped pipeline starts a run that stops at the decisions gate", async () => {
		await page.getByRole("radio", { name: TICKET_TITLE }).check();
		await page.getByRole("radio", { name: "200k tokens" }).check();
		await page.getByLabel("Pipeline").selectOption(shaped.id);
		await ev.shot(page, "pipelines-shaped");
		const sent = page.waitForRequest((r) => r.method() === "POST" && /\/webhook\/runs$/.test(r.url()));
		await page.getByRole("button", { name: "Start run" }).click();
		const body = (await sent).postDataJSON() as { pipeline?: string };
		ev.check("the start request names the pipeline", body.pipeline, shaped.id);
		await page.waitForURL(/\/runs\/[^/]+$/);
		runId = new URL(page.url()).pathname.split("/").pop() as string;
		await expect(page.getByText(/Waiting for your decisions, round 1 of 3/)).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("the run used the chosen pipeline", view.pipeline?.id, shaped.id);
		await ev.shot(page, "pipelines-decisions-gate");
	});

	await ev.step("A repo that names a default pipeline preselects it, and a run started there carries it", async () => {
		await cancelOpenRuns();
		await page.goto("/");
		const withDefault = api.targets.find((t) => (t as { pipeline?: string }).pipeline);
		if (!withDefault) throw new Error("the mock registry needs a target that names a default pipeline");
		const wanted = (withDefault as { pipeline?: string }).pipeline as string;
		await page.getByLabel("Repo").selectOption(withDefault.id);
		ev.check("the Pipeline select shows the repo's default", await page.getByLabel("Pipeline").inputValue(), wanted);
		await page.getByRole("radio", { name: TICKET_TITLE }).check();
		await page.getByRole("radio", { name: "200k tokens" }).check();
		await ev.shot(page, "pipelines-repo-default");
		const sent = page.waitForRequest((r) => r.method() === "POST" && /\/webhook\/runs$/.test(r.url()));
		await page.getByRole("button", { name: "Start run" }).click();
		const body = (await sent).postDataJSON() as { pipeline?: string };
		ev.check("the start request names no pipeline, the wrapper applies the repo's", body.pipeline, undefined);
		await page.waitForURL(/\/runs\/[^/]+$/);
		runId = new URL(page.url()).pathname.split("/").pop() as string;
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("the run used the repo's default pipeline", view.pipeline?.id, wanted);
		await cancelOpenRuns();
	});

	await ev.step("The Start page stays inside a narrow window", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		await page.goto("/");
		await expect(page.getByLabel("Pipeline")).toBeVisible();
		ev.check("narrow Start page has no horizontal scroll", await noHorizontalScroll(page), 0);
		await ev.shot(page, "pipelines-narrow");
	});

	await cancelOpenRuns();
	ev.check("console errors, page errors and failed requests", problems, []);
});

test("Spec templates: Start offers a template and auto mode for a shaping pipeline, and the run keeps what was chosen", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(300_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	const api = await targetList();
	const shaped = (api.pipelines ?? []).find((p) => p.id === "shaped");
	if (!shaped) throw new Error("the workspace template needs a shaped pipeline");
	const startShaped = async (choose: () => Promise<void>) => {
		await page.goto("/");
		await page.getByRole("radio", { name: TICKET_TITLE }).check();
		await page.getByRole("radio", { name: "200k tokens" }).check();
		await page.getByLabel("Pipeline").selectOption(shaped.id);
		await choose();
		const sent = page.waitForRequest((r) => r.method() === "POST" && /\/webhook\/runs$/.test(r.url()));
		await page.getByRole("button", { name: "Start run" }).click();
		const body = (await sent).postDataJSON() as { spec_template?: string; auto_spec?: boolean };
		await page.waitForURL(/\/runs\/[^/]+$/);
		return { body, runId: new URL(page.url()).pathname.split("/").pop() as string };
	};

	await ev.step("A shaping pipeline shows the template select with decision cards chosen, and the auto mode box", async () => {
		await page.goto("/");
		await page.getByLabel("Pipeline").selectOption(shaped.id);
		const select = page.getByLabel("Spec template");
		await expect(select).toBeVisible();
		ev.json("spec-templates", api);
		ev.check("the templates are the targets route's", await select.locator("option").allTextContents(), (api.spec_templates ?? []).map((t) => t.name));
		ev.check("decision cards is chosen", await select.inputValue(), "decision-cards");
		await expect(page.getByRole("checkbox", { name: /auto mode/i })).not.toBeChecked();
		await ev.shot(page, "spec-templates-default");
		await page.getByLabel("Pipeline").selectOption("default");
		await expect(page.getByLabel("Spec template")).toHaveCount(0);
		ev.check("the default pipeline has no template select", await page.getByLabel("Spec template").count(), 0);
	});

	await ev.step("Starting with the decision cards template untouched sends none, and the run keeps decision cards", async () => {
		const { body, runId } = await startShaped(async () => {});
		ev.check("the start request names no template", body.spec_template, undefined);
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("the run kept decision cards", (view.pipeline as { spec_template?: string }).spec_template, "decision-cards");
		await ev.shot(page, "spec-templates-decision-cards-run");
		await cancelOpenRuns();
	});

	await ev.step("Starting with the superpowers spec sends it, and the run keeps it", async () => {
		const { body, runId } = await startShaped(async () => {
			await page.getByLabel("Spec template").selectOption("superpowers");
			await ev.shot(page, "spec-templates-superpowers");
		});
		ev.check("the start request names the superpowers template", body.spec_template, "superpowers");
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("the run kept the superpowers template", (view.pipeline as { spec_template?: string }).spec_template, "superpowers");
		await cancelOpenRuns();
	});

	await ev.step("A superpowers run shows the spec's sections and the person's calls at the spec gate, and no plan", async () => {
		const { runId } = await startShaped(async () => {
			await page.getByLabel("Spec template").selectOption("superpowers");
		});
		await expect(page.getByText(/Waiting for your decisions, round 1/)).toBeVisible({ timeout: 90_000 });
		await page.getByRole("radio").nth(1).check();
		await page.getByRole("button", { name: "Send answers" }).click();
		await expect(page.getByText("Waiting for your approval of the spec")).toBeVisible({ timeout: 90_000 });
		const doc = page.getByRole("article", { name: "Superpowers spec" });
		await expect(doc).toBeVisible();
		ev.check("the sections of the spec", await doc.getByRole("heading", { level: 3 }).allTextContents(), ["Intent", "Goals", "Non-goals", "Approaches considered", "Design", "Your calls"]);
		ev.check("the approaches decision is listed first among the calls", (await page.getByRole("region", { name: "Your calls" }).getByRole("listitem").first().textContent())?.includes("Where to sign"), true);
		ev.check("the draft spec of decision cards is not shown", await page.getByLabel("Draft spec").count(), 0);
		ev.check("the run has no plan step", (await runView(runId)).steps?.some((st: { step: string }) => st.step === "plan") ?? false, false);
		await ev.shot(page, "superpowers-spec-gate", { fullPage: true });
		await page.getByRole("button", { name: "Approve spec" }).click();
		const approved = await apiReaches(runId, "AWAITING_MR_REVIEW");
		ev.check("approving the superpowers spec goes on to implement with no plan step", (approved.steps as { step: string }[]).map((st) => st.step).filter((n) => n === "plan" || n === "implement"), ["implement"]);
		await cancelOpenRuns();
	});

	await ev.step("Starting in auto mode sends it, and the run does not wait at the decisions gate for a person", async () => {
		const { body, runId } = await startShaped(async () => {
			await page.getByRole("checkbox", { name: /auto mode/i }).check();
			await ev.shot(page, "spec-templates-auto-mode");
		});
		ev.check("the start request turns auto mode on", body.auto_spec, true);
		await expect.poll(async () => (await runView(runId)).state, { timeout: 90_000, intervals: [1000] }).not.toBe("RUNNING");
		ev.json("auto-run", await runView(runId));
		await cancelOpenRuns();
	});

	await ev.step("The Start page stays inside a narrow window with the choices open", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		await page.goto("/");
		await page.getByLabel("Pipeline").selectOption(shaped.id);
		await expect(page.getByLabel("Spec template")).toBeVisible();
		ev.check("narrow Start page has no horizontal scroll", await noHorizontalScroll(page), 0);
		await ev.shot(page, "spec-templates-narrow");
	});

	await cancelOpenRuns();
	ev.check("console errors, page errors and failed requests", problems, []);
});

test("Claude run options: the Start page offers a reasoning effort next to the model, and it stays inside a narrow window", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();

	await ev.step("The Reasoning effort select lists the efforts the wrapper accepts, with the model default chosen", async () => {
		await page.goto("/");
		const effort = page.getByLabel("Reasoning effort");
		await expect(effort).toBeVisible();
		await expect(page.locator("input[name=ticket]").first()).toBeVisible();
		ev.check("options are the model default and the five efforts", await effort.locator("option").allTextContents(), ["model default", "low", "medium", "high", "xhigh", "max"]);
		ev.check("the model default is chosen", await effort.inputValue(), "");
		await effort.selectOption("high");
		ev.check("a chosen effort is kept", await effort.inputValue(), "high");
		await ev.shot(page, "effort-high");
	});

	await ev.step("The Start page stays inside a narrow window", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		await page.goto("/");
		await expect(page.getByLabel("Reasoning effort")).toBeVisible();
		ev.check("narrow Start page has no horizontal scroll", await noHorizontalScroll(page), 0);
		await ev.shot(page, "effort-narrow");
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});

test("A failed run waits for Restart or Cancel: Restart runs the failed step again, Cancel ends the run", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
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
test("A run that investigates first: the findings are read at their own gate, sent back once, then approved", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	let runId = "";

	await ev.step("The run stops at the investigation gate and the page shows the findings as markdown", async () => {
				const started = await startRun("2", "200k", "investigate-first");
		ev.check("the run is accepted", started.status, 202);
		runId = started.body.run_id ?? "";
		await page.goto(`/runs/${runId}`);
		await expect(page.getByText("Waiting for your approval of the investigation")).toBeVisible({ timeout: 90_000 });
		await expect(page.getByRole("heading", { name: "Findings" })).toBeVisible();
		const view = await apiReaches(runId, "AWAITING_INVESTIGATION_APPROVAL");
		ev.check("API gate", `${view.gate?.kind} v${view.gate?.artifact?.version} left ${view.gate?.reworks_left}`, "investigation v1 left 3");
		ev.check("the size the session proposed is selected", await page.getByRole("radio", { name: "small" }).isChecked(), true);
		ev.check("nothing from the findings runs or loads as html", `${await page.locator("main script").count()} ${await page.locator("main img").count()}`, "0 0");
		ev.check("the badge says approval", await page.getByText("Waiting for approval").count() > 0, true);
		await expect(page.getByRole("list", { name: "Artifacts" }).getByText("investigation.md")).toBeVisible();
		ev.json("run-investigation", view);
		await ev.shot(page, "investigation-gate", { fullPage: true });
	});

	await ev.step("Sending the findings back with a size reruns the investigation as version 2", async () => {
		await page.getByRole("radio", { name: "large" }).check();
		await page.getByRole("button", { name: "Send back" }).click();
		await page.getByRole("textbox", { name: "Feedback" }).fill("Check the retry path too.");
		await page.getByRole("button", { name: "Send and investigate again" }).click();
		await expect(page.getByText("You can send the findings back 2 more times.")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_INVESTIGATION_APPROVAL");
		ev.check("API gate", `v${view.gate?.artifact?.version} left ${view.gate?.reworks_left}`, "v2 left 2");
		ev.check("the investigate step ran twice", view.steps.filter((r) => r.step === "investigate").length, 2);
		await expect(page.getByRole("list", { name: "Artifacts" }).getByRole("link", { name: "version 2" }).first()).toBeVisible();
		await ev.shot(page, "investigation-rework", { fullPage: true });
	});

	await ev.step("Approving the findings continues to the plan gate", async () => {
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		ev.check("steps in order", view.steps.map((r) => r.step).slice(0, 6).join(","), "fetch_ticket,investigate,approve_investigation,investigate,approve_investigation,plan");
	});
});

test("A run that shapes first: decisions are answered as cards beside the draft spec, then the spec is approved", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	const seen = problems.length;
	await resetMock();
	await cancelOpenRuns();
	let runId = "";

	await ev.step("The run stops at the decisions gate with a card per open decision beside the draft spec", async () => {
				const started = await startRun("2", "200k", "shaped");
		ev.check("the run is accepted", started.status, 202);
		runId = started.body.run_id ?? "";
		await page.goto(`/runs/${runId}`);
		await expect(page.getByText(/Waiting for your decisions, round 1 of 3/)).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("API gate", `${view.gate?.kind} round ${view.gate?.round} open ${view.gate?.open?.length}`, "decisions round 1 open 2");
		ev.check("a card for each open decision", await page.locator("fieldset legend").count(), 2);
		ev.check("each recommendation is badged and preselected", `${await page.getByText("Recommended").count()} ${await page.getByRole("radio", { checked: true }).count()}`, "2 2");
		await expect(page.getByLabel("Draft spec")).toBeVisible();
		ev.check("nothing from the spec runs or loads as html", `${await page.locator("main script").count()} ${await page.locator("main img:not([data-size])").count()}`, "0 0");
		const frame = page.locator("iframe[title^='Picture for']");
		await expect(frame).toHaveCount(1);
		ev.check("the decision picture sits in a frame with no permissions", await frame.getAttribute("sandbox"), "");
		await expect(page.frameLocator("iframe[title^='Picture for']").locator("svg")).toBeVisible();
		ev.json("run-shaping", view);
		await ev.shot(page, "decisions-desktop", { fullPage: true });
		const wide = page.viewportSize() as { width: number; height: number };
		await page.setViewportSize({ width: 390, height: 800 });
		const cards = await page.locator("fieldset").first().boundingBox();
		const preview = await page.getByLabel("Draft spec").boundingBox();
		ev.check("narrow: the draft spec is stacked below the cards", (preview?.y ?? 0) > (cards?.y ?? 0), true);
		ev.check("narrow: no horizontal scroll", await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
		await ev.shot(page, "decisions-narrow", { fullPage: true });
		await page.setViewportSize(wide);
	});

	await ev.step("Answering the round moves the run to the spec gate", async () => {
		await page.getByRole("radio").nth(1).check();
		await page.getByRole("button", { name: "Send answers" }).click();
		await expect(page.getByText("Waiting for your approval of the spec")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_SPEC_APPROVAL");
		ev.check("API gate", `${view.gate?.kind} revisions left ${view.gate?.revisions_left}`, "spec revisions left 3");
		await expect(page.getByLabel("Draft spec")).toBeVisible();
		ev.json("run-spec", view);
		await ev.shot(page, "spec-gate", { fullPage: true });
	});

	await ev.step("The spec gate keeps every decision in a list filtered by tier, and compares version 2 with version 1", async () => {
		await page.getByText(/All decisions \(2\)/).click();
		const list = page.getByRole("list", { name: "Decisions" });
		ev.check("both decisions are listed", await list.getByRole("listitem").count(), 2);
		ev.check("the asked ones were answered by the person", await list.getByText("(you)").count(), 2);
		await page.getByRole("button", { name: /^Agent calls/ }).click();
		ev.check("no decision is an agent call", await list.getByRole("listitem").count(), 0);
		await page.getByRole("button", { name: /^Asked/ }).click();
		ev.check("both decisions are asked ones", await list.getByRole("listitem").count(), 2);
		await expect(page.getByRole("list", { name: "Differences" })).toContainText("status open to closed", { timeout: 30_000 });
		await ev.shot(page, "spec-gate-decision-list", { fullPage: true });
	});

	await ev.step("Reopen puts a decision into the next round, which the run API shows", async () => {
		await page.getByRole("button", { name: "Reopen Where to sign" }).click();
		await expect(page.getByRole("heading", { name: /Waiting for your decisions, round 2/ })).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("API gate asks the reopened decision again", `${view.gate?.kind} open ${view.gate?.open?.join(",")}`, "decisions open d1");
		ev.check("a card for the reopened decision", await page.locator("fieldset legend").count(), 1);
		await page.getByText(/All decisions \(2\)/).click();
		await expect(page.getByText("reopened 1x")).toBeVisible();
		ev.json("run-reopened", view);
		await ev.shot(page, "decisions-reopened", { fullPage: true });
		await page.getByRole("button", { name: "Send answers" }).click();
		await expect(page.getByText("Waiting for your approval of the spec")).toBeVisible({ timeout: 90_000 });
	});

	await ev.step("Approving the spec makes it the plan: the run goes on to implement and stops at the MR review", async () => {
		await expect(page.getByRole("alert")).toHaveCount(0);
		await page.getByRole("button", { name: "Approve spec" }).click();
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_MR_REVIEW");
		ev.check("steps in order, with no plan step", view.steps.map((r) => r.step).slice(0, 10).join(","), "fetch_ticket,shape,answer_decisions,shape,approve_spec,shape,answer_decisions,shape,approve_spec,implement");
	});
	// Chrome logs the sandbox refusing script in the decision picture's frame: on Playwright's probe above, and again at times
	// when the second round draws the frame anew. That is the permission holding, not a fault. It is filtered and checked at
	// the end, because the next journey's check reads the same list and would fail on what this page logged late.
	problems.splice(seen, problems.length, ...problems.slice(seen).filter((m) => !m.includes("Blocked script execution in 'about:srcdoc'")));
	ev.check("console errors, page errors and failed requests", problems, []);
});

test("A figure in the spec: opens fitted then at actual size, a note redraws it, and the pair downloads", async ({ page }) => {
	test.skip(readOnlyTracker, "the stack runs the JIRA tracker: see the read-only tracker journey");
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	await resetMock();
	await cancelOpenRuns();
	let runId = "";
	const picture = page.getByRole("img", { name: "How a message is signed" });

	await ev.step("The decisions gate shows the figure the shaper drew, exported by the engine, fitted to the window", async () => {
		const started = await startRun("2", "200k", "shaped");
		ev.check("the run is accepted", started.status, 202);
		runId = started.body.run_id ?? "";
		await page.goto(`/runs/${runId}`);
		await expect(page.getByText(/Waiting for your decisions, round 1 of 3/)).toBeVisible({ timeout: 90_000 });
		await expect(picture).toBeVisible({ timeout: 30_000 });
		ev.check("the figure opens fitted", await picture.getAttribute("data-size"), "fit");
		ev.check("it is an image, so no script of the file runs", `${await picture.evaluate((e) => e.tagName)} ${(await picture.getAttribute("src"))?.startsWith("data:image/svg+xml")}`, "IMG true");
		await ev.shot(page, "figure-fitted", { fullPage: true });
	});

	await ev.step("A press switches the figure to its actual size, a drag pans it, and the next press fits it again", async () => {
		await page.getByRole("button", { name: /at actual size$/ }).click();
		ev.check("actual size", await picture.getAttribute("data-size"), "actual");
		const frame = page.getByTestId("figure-frame");
		const box = (await frame.boundingBox()) as { x: number; y: number; width: number; height: number };
		await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
		await page.mouse.down();
		await page.mouse.move(box.x + box.width / 2 - 60, box.y + box.height / 2, { steps: 5 });
		await page.mouse.up();
		ev.check("the drag did not switch the size", await picture.getAttribute("data-size"), "actual");
		await ev.shot(page, "figure-actual-size", { fullPage: true });
		await page.getByRole("button", { name: /to the window$/ }).click();
		ev.check("fitted again", await picture.getAttribute("data-size"), "fit");
	});

	await ev.step("A note on the selected figure comes back as a redrawn pair, marked in the next version", async () => {
		await page.getByRole("button", { name: "Write a note on this figure" }).click();
		await page.getByRole("textbox", { name: /What should change in/ }).fill("show the retry path");
		await ev.shot(page, "figure-note", { fullPage: true });
		await page.getByRole("button", { name: "Redraw figures only" }).click();
		await expect(page.getByText(/Waiting for your decisions, round 2 of 3/)).toBeVisible({ timeout: 90_000 });
		await expect(page.getByText("Redrawn", { exact: true })).toBeVisible({ timeout: 30_000 });
		const view = await apiReaches(runId, "AWAITING_DECISIONS");
		ev.check("both decisions are still open: only the figure changed", `${view.gate?.kind} open ${view.gate?.open?.join(",")}`, "decisions open d1,d2");
		const versions = Object.fromEntries((await runArtifacts(runId)).artifacts.map((a) => [a.name, a.current]));
		ev.check("the source and the image are each at version 2", `${versions["figure-flow.drawio"]} ${versions["figure-flow.drawio.svg"]}`, "2 2");
		await ev.shot(page, "figure-redrawn", { fullPage: true });
	});

	await ev.step("The pair downloads", async () => {
		const [svg] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Download flow.drawio.svg" }).click()]);
		ev.check("the image's file name", svg.suggestedFilename(), "flow.drawio.svg");
		const [source] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download flow.drawio" }).click()]);
		ev.check("the source's file name", source.suggestedFilename(), "flow.drawio");
		ev.check("the source carries the note", (await (await import("node:fs/promises")).readFile((await source.path()) as string, "utf8")).includes("show the retry path"), true);
	});
	ev.check("console errors, page errors and failed requests", problems, []);
});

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

test("A read-only tracker: only labelled tickets are offered, the run completes, and the page shows the tracker writes as skipped", async ({ page }) => {
	test.skip(!readOnlyTracker, "needs the JIRA tracker: run.sh web both -- --tracker jira");
	test.setTimeout(240_000);
	const ev = evidenceFor(test.info());
	watch(page);
	let runId = "";

	await ev.step("Home lists only the tickets that carry the sandbox label", async () => {
		await page.goto("/");
		await expect(page.getByRole("heading", { name: "Pick a ticket" })).toBeVisible();
		const tickets = await ticketList();
		await expect(page.locator("input[name=ticket]")).toHaveCount(tickets.length);
		ev.check("tickets on the page equal the tickets the API lists", await page.locator("input[name=ticket]").count(), tickets.length);
		ev.check("every listed ticket is read-only", tickets.every((t) => (t as { read_only?: boolean }).read_only === true), true);
		ev.check("the ticket without the label is not offered", await page.locator("input[name=ticket][value=HOOK-101]").count(), 0);
		const teams = [...new Set(tickets.map((t) => (t as { team?: string }).team))].sort();
		ev.check("the page has one section per team", await page.getByRole("group").filter({ has: page.locator("input[name=ticket]") }).evaluateAll((g) => g.map((e) => e.getAttribute("aria-label")).sort()), teams);
		ev.check("every ticket shows its JIRA status, To Do", await page.getByText("To Do", { exact: true }).count(), tickets.length);
		ev.check("a Done, a Rejected and an In Progress ticket that carry the label are not offered", await page.locator("input[name=ticket][value=HOOK-901], input[name=ticket][value=BILL-901], input[name=ticket][value=AUTH-901]").count(), 0);
		ev.json("tickets", tickets);
		await ev.shot(page, "jira-home");
	});

	await ev.step("A run reaches the plan gate with the ticket read from JIRA", async () => {
		runId = await startFromHome(page, "HOOK-102");
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "AWAITING_PLAN_APPROVAL");
		ev.check("the run's ticket is marked read-only", view.ticket?.read_only, true);
		await ev.shot(page, "jira-plan-gate");
	});

	await ev.step("Both gates approved: the run completes with no failure", async () => {
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 120_000 });
		await apiReaches(runId, "AWAITING_MR_REVIEW", 120);
		await page.getByRole("button", { name: "Approve" }).click();
		await expect(page.getByText("Completed", { exact: true })).toBeVisible({ timeout: 90_000 });
		const view = await apiReaches(runId, "COMPLETED");
		ev.check("API state", view.state, "COMPLETED");
		ev.check("the result links the merge request and holds no comment id", `${/^https?:\/\//.test(view.result?.mr_url ?? "")} ${view.result?.comment_id ?? null}`, "true null");
		ev.check("the run has no warning", view.warnings, []);
		ev.json("run-final", view);
	});

	await ev.step("The Tracker and MR strip says read-only and lists the skipped writes", async () => {
		await expect(page.getByText("Tracker and MR", { exact: true })).toBeVisible();
		await expect(page.getByText("The tracker is read-only: the agent does not write to the ticket")).toBeVisible();
		await expect(page.getByText("read-only", { exact: true })).toBeVisible();
		const view = await runView(runId);
		const skips = page.getByRole("list", { name: "Skipped tracker writes" }).getByRole("listitem");
		ev.check("skipped writes on the page equal the API", await skips.count(), view.skipped?.length);
		expect(view.skipped?.length).toBeGreaterThan(0);
		ev.check("no out-of-sync text on a read-only tracker", await page.getByText(/out of sync|expected/).count(), 0);
		ev.check("no Reapply status button", await page.getByRole("button", { name: "Reapply status" }).count(), 0);
		ev.check("warnings on the Tracker and MR strip", await page.getByRole("list", { name: "Warnings" }).count(), 0);
		await ev.shot(page, "jira-completed", { fullPage: true });
	});

	await ev.step("The Comment step is shown as skipped, not failed", async () => {
		const view = await runView(runId);
		ev.check("API Comment step", view.steps.filter((r) => r.step === "comment").map((r) => r.status), ["skipped"]);
		await expect(page.getByText(/Skipped: /).first()).toBeVisible();
		await expect(page.getByText("Failed", { exact: true })).toHaveCount(0);
	});

	await ev.step("A narrow window keeps the run page inside the window", async () => {
		await page.setViewportSize({ width: 390, height: 800 });
		for (const route of ["/", `/runs/${runId}`]) {
			await page.goto(route);
			await page.waitForLoadState("networkidle");
			ev.check(`horizontal overflow at 390px on ${route}`, await noHorizontalScroll(page), 0);
		}
		await ev.shot(page, "jira-narrow-run-page", { fullPage: true });
	});

	ev.check("console errors, page errors and failed requests", problems, []);
});
