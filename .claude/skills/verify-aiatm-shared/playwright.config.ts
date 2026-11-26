import { existsSync, readdirSync } from "node:fs";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

// run.sh exports these; the fallbacks keep a bare `playwright test --config` invocation working.
const sharedDir = import.meta.dirname;
const skillsRoot = path.resolve(sharedDir, "..");
const repoRoot = path.resolve(skillsRoot, "../..");
const evidenceDir =
	process.env.AIATM_VERIFY_EVIDENCE_DIR ?? path.join(repoRoot, ".verify-evidence");
process.env.AIATM_VERIFY_EVIDENCE_DIR = evidenceDir;
process.env.AIATM_VERIFY_RUN_ID ??= new Date()
	.toISOString()
	.replace(/[-:]/g, "")
	.replace(/\..*/, "")
	.replace("T", "-");

const chrome = process.env.AIATM_VERIFY_CHROME;

// Every sibling skill named verify-aiatm-<domain> that ships a verify.spec.ts becomes a project called <domain>,
// so a new domain skill needs no edit here.
const domains = readdirSync(skillsRoot)
	.filter(
		(dir) =>
			dir.startsWith("verify-aiatm-") &&
			dir !== "verify-aiatm-shared" &&
			existsSync(path.join(skillsRoot, dir, "verify.spec.ts")),
	)
	.map((dir) => {
		const name = dir.replace("verify-aiatm-", "");
		return {
			name,
			testDir: path.join(skillsRoot, dir),
			testMatch: "verify.spec.ts",
			outputDir: path.join(
				evidenceDir,
				name,
				process.env.AIATM_VERIFY_RUN_ID as string,
				"playwright-output",
			),
		};
	});

export default defineConfig({
	fullyParallel: false,
	workers: 1,
	retries: 0,
	reporter: [["list"]],
	outputDir: path.join(evidenceDir, ".playwright-last-run"),
	use: {
		baseURL: process.env.AIATM_VERIFY_WEB_URL,
		...devices["Desktop Chrome"],
		// Without these two flags headless Chromium never finishes a screenshot on WSL2 (no GPU), even for a blank page.
		launchOptions: {
			...(chrome ? { executablePath: chrome } : {}),
			args: ["--disable-gpu", "--disable-software-rasterizer"],
		},
		trace: "on",
		// A locator that never appears fails in seconds and names itself, not at the end of the test timeout.
		actionTimeout: 20_000,
	},
	projects: domains,
});
