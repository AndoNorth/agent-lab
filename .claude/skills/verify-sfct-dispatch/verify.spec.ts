import { expect, test } from "@playwright/test";
import { evidenceFor } from "../verify-sfct-shared/lib/evidence";
import { cancelOpenRuns, resetMock, runView } from "../verify-sfct-shared/lib/product";

// A run started from the Start page, as a person does, with a dummy Claude token in the token field, on a stack whose
// agent runs through hc_dispatch against the stand-in dispatch host. The run page's Steps list is the second thing proved:
// it names Preflight, Plan and Implement, which only a dispatching harness produces.
const TICKET_TITLE = /HOOK-102: Sign webhook payloads/;
const DUMMY_TOKEN = `sk-ant-oat01-DUMMY${Math.random().toString(36).slice(2, 14)}`;

test.beforeAll(async () => {
	await resetMock();
	await cancelOpenRuns();
});
test.afterAll(async () => {
	await cancelOpenRuns();
});

test("Start with a token: the run page shows Preflight, Plan and Implement run on the dispatch host", async ({ page }) => {
	test.setTimeout(300_000);
	const ev = evidenceFor(test.info());
	let runId = "";

	await ev.step("Start takes the ticket, a budget, the model and a dummy token", async () => {
		await page.goto("/");
		await page.getByRole("radio", { name: TICKET_TITLE }).check();
		await page.getByRole("radio", { name: "100k tokens" }).check();
		await page.getByLabel("Claude token (optional)").fill(DUMMY_TOKEN);
		await page.getByLabel("Model", { exact: true }).selectOption("haiku");
		await page.getByLabel("Reasoning effort").selectOption("low");
		ev.check("the token field hides what was typed", await page.getByLabel("Claude token (optional)").getAttribute("type"), "password");
		await ev.shot(page, "dispatch-start-ready");
	});

	await ev.step("Start run opens the run page, which passes Preflight and stops at the plan gate", async () => {
		await page.getByRole("button", { name: "Start run" }).click();
		await page.waitForURL(/\/runs\/[^/]+$/);
		runId = new URL(page.url()).pathname.split("/").pop() as string;
		await expect(page.getByText("Waiting for your approval of the plan")).toBeVisible({ timeout: 120_000 });
		const steps = page.getByRole("list", { name: "Steps" });
		await expect(steps).toContainText("Preflight");
		await expect(steps).toContainText("Plan");
		const view = await runView(runId);
		ev.check("API steps at the plan gate", view.steps.map((r) => r.step).slice(0, 4).join(","), "fetch_ticket,preflight,plan,approve_plan");
		ev.check("API: Preflight is done", view.steps.find((r) => r.step === "preflight")?.status, "done");
		const plan = (await page.locator("pre").first().textContent()) ?? "";
		ev.check("the plan on the page is the fake claude's", plan.includes("Add a line saying the change was made"), true);
		// The run asked for the haiku alias: the row names the model id the session reported, and the plan's tool call.
		const planRow = steps.getByRole("listitem").filter({ hasText: /^Plan/ });
		await expect(planRow).toContainText("claude-haiku-5-5 (low)");
		await expect(planRow).toContainText("1 tool call");
		const planDetail = view.steps.find((r) => r.step === "plan")?.detail;
		ev.check("API: the plan step's model is the id the session reported", planDetail?.model, "claude-haiku-5-5");
		ev.check("API: the plan step's tool calls", planDetail?.tool_calls, 1);
		await ev.shot(page, "dispatch-plan-gate");
	});

	await ev.step("Approving the plan runs Implement on the dispatch host and stops at the MR review", async () => {
		await page.getByRole("button", { name: "Approve", exact: true }).click();
		await expect(page.getByText("Waiting for your approval of the merge request")).toBeVisible({ timeout: 180_000 });
		const steps = page.getByRole("list", { name: "Steps" });
		await expect(steps.getByRole("listitem").filter({ hasText: "Implement" })).toContainText("claude-haiku-5-5 (low)");
		const view = await runView(runId);
		ev.check("API: implement is done", view.steps.find((r) => r.step === "implement")?.status, "done");
		ev.check("API: the merge request is open", Boolean(view.mr?.id), true);
		await ev.shot(page, "dispatch-mr-gate");
	});
});
