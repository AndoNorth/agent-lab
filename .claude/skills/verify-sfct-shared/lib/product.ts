/**
 * The product's own HTTP API through this copy's n8n, read as a second view beside the page: what a verifier saw on
 * screen is only proof when the API agrees. Every call goes to SFCT_N8N_URL, the isolated stack, never to a default port.
 */
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const base = (): string => process.env.SFCT_N8N_URL as string;
const mockAdmin = (): string => process.env.SFCT_MOCK_ADMIN_DIRECT_URL as string;

async function getJson<T>(url: string): Promise<T> {
	const res = await fetch(url, { signal: AbortSignal.timeout(30_000) });
	if (!res.ok) throw new Error(`GET ${url} answered ${res.status}`);
	return (await res.json()) as T;
}

export interface RunView {
	run_id: string;
	state: string;
	current_step: string | null;
	ticket?: { key: string; title: string; read_only?: boolean } | null;
	budget: { spent_tokens: number; total_tokens: number };
	result?: { mr_url: string; comment_id?: string | null } | null;
	gate?: unknown;
	steps: {
		step: string;
		iteration?: number;
		status?: string;
		detail?: { model?: string | null; effort?: string; turns?: number; tool_calls?: number } | null;
	}[];
	skipped?: { kind: string; message: string }[];
	warnings?: unknown[];
	error?: { step: string; message: string } | null;
	mr?: { id: string; branch?: string } | null;
	[key: string]: unknown;
}

/** The backends the stack runs, as `/webhook/profile` names them: a journey picks the tracker it can drive from this. */
export const profile = (): Promise<{ tracker: string; codehost: string }> => getJson(`${base()}/webhook/profile`);
export const runView = (id: string): Promise<RunView> => getJson(`${base()}/webhook/run?id=${encodeURIComponent(id)}`);
/** The artifacts a run stored, each with its newest version. */
export const runArtifacts = (id: string): Promise<{ artifacts: { name: string; current: number }[] }> =>
	getJson(`${base()}/webhook/run-artifact?id=${encodeURIComponent(id)}`);
export const runList = (): Promise<{ run_id: string; state: string; step_started_at?: string | null }[]> => getJson(`${base()}/webhook/runs`);
export const runSync = (id: string): Promise<{ in_sync: boolean; mr: { state: string; ci?: string; in_sync: boolean } | null }> =>
	getJson(`${base()}/webhook/run-sync?id=${encodeURIComponent(id)}`);
export interface TargetList {
	default: string;
	targets: { id: string; name: string; kind: string; workdirs: string[]; write: boolean; pipeline?: string }[];
	pipelines?: { id: string; name: string; shapes?: boolean; spec_template?: string }[];
	spec_templates?: { id: string; name: string }[];
	default_pipeline?: string | null;
}
/** The repos a run can work in, as the Start page reads them. */
export const targetList = (): Promise<TargetList> => getJson(`${base()}/webhook/targets`);
export const ticketList = (): Promise<{ id: string; key: string; title: string }[]> => getJson(`${base()}/webhook/tickets`);

/** The mock service back at its seeds, so a journey starts from the same tickets every time. Only the mock has this. */
export async function resetMock(): Promise<void> {
	const res = await fetch(`${mockAdmin()}/reset`, { method: "POST", signal: AbortSignal.timeout(30_000) });
	if (!res.ok) throw new Error(`the mock service did not reset: ${res.status}`);
}

/** Opens an issue on the mock GitHub as an author of the given `author_association` (OWNER, MEMBER, COLLABORATOR, NONE, ...) and returns its number. Only the mock GitHub has this; `resetMock` removes it. */
export async function makeMockIssue(title: string, login: string, authorAssociation: string): Promise<string> {
	const res = await fetch(`${mockAdmin()}/github/issue`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ title, login, author_association: authorAssociation }),
		signal: AbortSignal.timeout(30_000),
	});
	if (!res.ok) throw new Error(`the mock GitHub did not make the issue: ${res.status}`);
	return String(((await res.json()) as { number: number }).number);
}

/** Sets the pipeline status (a GitLab status, or null for none) and the state of the mock GitLab's merge requests of a branch. Only the mock GitLab has this. */
export async function setMockGitlabMr(branch: string, change: { pipeline?: string | null; state?: string }): Promise<void> {
	const res = await fetch(`${mockAdmin()}/gitlab/merge-request`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ branch, ...change }),
		signal: AbortSignal.timeout(30_000),
	});
	if (!res.ok) throw new Error(`the mock GitLab refused ${JSON.stringify(change)} for ${branch}: ${res.status}`);
}

/** Makes the mock tracker, code host or model fail every call until `clearFailures`. Only the mock has this. */
export async function failUntilCleared(target: "tracker" | "codehost" | "llm", mode: string): Promise<void> {
	const res = await fetch(`${base()}/webhook/dev/failures`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ target, mode, until_cleared: true }),
		signal: AbortSignal.timeout(30_000),
	});
	if (!res.ok) throw new Error(`the failure rule was refused: ${res.status}`);
}

export async function clearFailures(): Promise<void> {
	await fetch(`${base()}/webhook/dev/failures`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ clear: true }),
		signal: AbortSignal.timeout(30_000),
	});
}

/** Starts a run through the product's own webhook, as the page's Start button does, and returns the status and body. */
export async function startRun(ticketId: string, preset: string, pipeline?: string): Promise<{ status: number; body: { run_id?: string; error?: string } }> {
	const res = await fetch(`${base()}/webhook/runs`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ ticket_id: ticketId, budget_preset: preset, ...(pipeline ? { pipeline } : {}) }),
		signal: AbortSignal.timeout(30_000),
	});
	return { status: res.status, body: await res.json() };
}

/** Sends a gate action through the product's own webhook, as the run page's buttons do, and returns the status and body. */
export async function actOnRun(runId: string, action: string): Promise<{ status: number; body: { state?: string; error?: string } }> {
	const res = await fetch(`${base()}/webhook/run-action`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({ run_id: runId, action }),
		signal: AbortSignal.timeout(30_000),
	});
	return { status: res.status, body: await res.json() };
}

/** Cancels every run that has not ended (a FAILED run waits for a restart, so it is open), so nothing this journey started holds a ticket afterwards. */
export async function cancelOpenRuns(): Promise<void> {
	for (let attempt = 0; attempt < 30; attempt++) {
		const open = (await runList()).filter((r) => !["COMPLETED", "CANCELLED"].includes(r.state));
		if (open.length === 0) return;
		for (const run of open) {
			await fetch(`${base()}/webhook/run-action`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ run_id: run.run_id, action: "cancel" }),
			});
		}
		await new Promise((resolve) => setTimeout(resolve, 1000));
	}
}

/** `GET /webhook/run-metrics`: one run's metrics, the answer the run page reads its resource peak from. */
export const runMetrics = (id: string): Promise<{ resource_peak: { cpu_pct: { value: number }; mem_bytes: { value: number }; methods: string[] } | null; sampler: string }> =>
	getJson(`${base()}/webhook/run-metrics?id=${encodeURIComponent(id)}`);

/** `GET /webhook/metrics?group=resources&by=run`: each run's own peak over the last hour. */
export const runPeakByRun = async (runId: string): Promise<{ cpu_pct: number; mem_bytes: number } | undefined> =>
	(await getJson<{ runs: { run_id: string; peak: { cpu_pct: number; mem_bytes: number } }[] }>(`${base()}/webhook/metrics?group=resources&window=1h&by=run`)).runs.find((r) => r.run_id === runId)?.peak;

/**
 * Runs `body` while the real host sampler reports to this copy's wrapper and a real process works in a folder named
 * for the run under the sampler's worktree root, as the factory's runs do. The sampler, the process and the folder are
 * stopped and removed afterwards, whatever `body` does. A sampler that exits before then fails `body` at once with the
 * end of what it printed, since no sample will come.
 */
export async function whileSampling(runId: string, body: () => Promise<void>): Promise<void> {
	const root = mkdtempSync(join(tmpdir(), "sfct-verify-worktrees-"));
	const folder = join(root, runId);
	mkdirSync(folder);
	const busy = spawn("sh", ["-c", "while :; do :; done"], { cwd: folder, stdio: "ignore" });
	const sampler = spawn(
		"uv",
		["run", "--frozen", "python", "-m", "ticket_agent.sampler", "--worktrees", root, "--claude-logs", join(root, "no-claude-logs"), "--interval", "2"],
		{
			cwd: resolve(import.meta.dirname, "../../../../python"),
			env: { ...process.env, SFCT_WRAPPER_URL: `http://localhost:${process.env.SFCT_WRAPPER_PORT}` },
			stdio: ["ignore", "ignore", "pipe"],
		},
	);
	// Read all along, or the sampler blocks once the pipe fills; only the end is kept for the failure message.
	let printed = "";
	sampler.stderr.on("data", (chunk: Buffer) => {
		printed = (printed + chunk.toString()).slice(-2000);
	});
	let stopping = false;
	const stop = (): void => {
		stopping = true;
		busy.kill("SIGKILL");
		sampler.kill("SIGTERM");
	};
	// The busy loop pins a CPU core, so it must not outlive a worker that a timeout or a crash ends before `finally` runs.
	process.once("exit", stop);
	const failed = new Promise<never>((_, reject) => {
		for (const child of [busy, sampler]) child.once("error", (err) => reject(new Error(`could not start ${child.spawnargs[0]}: ${err.message}`)));
		sampler.once("close", (code, signal) => {
			if (!stopping) reject(new Error(`the sampler exited (${signal ?? `code ${code}`}) before the step ended: ${printed.trim() || "it printed nothing"}`));
		});
	});
	try {
		await Promise.race([body(), failed]);
	} finally {
		process.off("exit", stop);
		stop();
		rmSync(root, { recursive: true, force: true });
	}
}

/** `GET /webhook/metrics?group=<group>&window=<window>`: one group of the metrics API, as the flow strip and /resources read it. */
export const metricsGroup = (group: "summary" | "flow" | "cost" | "resources", window: string): Promise<any> =>
	getJson(`${base()}/webhook/metrics?group=${group}&window=${window}`);
