import { appendFileSync, mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { type Page, type TestInfo, expect, test } from "@playwright/test";

/**
 * Evidence for one domain run: <AIATM_VERIFY_EVIDENCE_DIR>/<domain>/<run-id>/
 *   transcript.log   every step and assertion, in order, with the observed values
 *   screenshots/     NN-<name>.png, numbered in capture order
 *   data/            JSON dumps (DB rows, emails, domain-code output)
 * The directory is gitignored and cleanup.sh never removes it.
 */
export class Evidence {
	readonly dir: string;
	private shots = 0;
	private readonly started = Date.now();

	constructor(readonly domain: string) {
		this.dir = path.join(
			process.env.AIATM_VERIFY_EVIDENCE_DIR as string,
			domain,
			process.env.AIATM_VERIFY_RUN_ID as string,
		);
		mkdirSync(path.join(this.dir, "screenshots"), { recursive: true });
		mkdirSync(path.join(this.dir, "data"), { recursive: true });
	}

	log(line: string): void {
		const elapsed = ((Date.now() - this.started) / 1000).toFixed(1);
		const text = `[+${elapsed}s] ${line}`;
		appendFileSync(path.join(this.dir, "transcript.log"), `${text}\n`);
		console.log(text);
	}

	/** One user-visible action; the transcript records it before and after it ran. */
	async step<T>(title: string, body: () => Promise<T>): Promise<T> {
		this.log(`STEP ${title}`);
		return test.step(title, body);
	}

	/** Records an observed value, then asserts it. A passing line in the transcript is a verified fact. */
	check<T>(label: string, actual: T, expected: T | RegExp): void {
		this.log(`CHECK ${label}: observed ${JSON.stringify(actual)}`);
		if (expected instanceof RegExp) {
			expect(String(actual), label).toMatch(expected);
		} else {
			expect(actual as unknown, label).toEqual(expected);
		}
	}

	async shot(page: Page, name: string, options?: { fullPage?: boolean }): Promise<string> {
		this.shots += 1;
		const file = path.join(
			this.dir,
			"screenshots",
			`${String(this.shots).padStart(2, "0")}-${name}.png`,
		);
		await page.screenshot({ path: file, fullPage: options?.fullPage ?? false });
		// Path only: a query string can carry OAuth client ids or one-time tokens.
		const { origin, pathname } = new URL(page.url());
		this.log(`SHOT ${file} (at ${origin}${pathname})`);
		return file;
	}

	json(name: string, data: unknown): void {
		const file = path.join(this.dir, "data", `${name}.json`);
		writeFileSync(file, `${JSON.stringify(data, null, "\t")}\n`);
		this.log(`DATA ${file}`);
	}
}

const byDomain = new Map<string, Evidence>();

/** One Evidence per domain per worker, so screenshot numbering continues across tests instead of restarting. */
export function evidenceFor(testInfo: TestInfo): Evidence {
	const domain = testInfo.project.name;
	let ev = byDomain.get(domain);
	if (!ev) {
		ev = new Evidence(domain);
		byDomain.set(domain, ev);
	}
	return ev;
}
