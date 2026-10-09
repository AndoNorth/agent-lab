// Playwright smoke-check for the Canvas dashboard (see connect-to-remote-oh.md).
// Run from the repo root, where `playwright` is a resolvable dependency:
//   node ops-docs/debug_canvas.mjs "http://localhost:3001/conversations/<id>?backend=<backend-id>"
// Dumps console errors, failed responses, and a screenshot to your scratchpad,
// and auto-clicks past the "Skip for now" first-run wizard if it appears.
import { chromium } from 'playwright';

const url = process.argv[2];
if (!url) {
  console.error('usage: node debug_canvas.mjs <url>');
  process.exit(1);
}

const browser = await chromium.launch();
const page = await browser.newPage();

page.on('console', (msg) => console.log(`[console:${msg.type()}]`, msg.text()));
page.on('pageerror', (err) => console.log('[pageerror]', err.message));
page.on('response', (res) => {
  if (!res.ok()) console.log('[response]', res.status(), res.url());
});

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 }).catch((e) => console.log('[goto error]', e.message));
await page.waitForTimeout(2000);

const skip = page.getByText('Skip for now');
if (await skip.count()) {
  await skip.click();
  await page.waitForTimeout(3000);
}

console.log('--- URL ---', page.url());
console.log('--- BODY TEXT (first 2500 chars) ---');
console.log((await page.textContent('body'))?.slice(0, 2500));
await page.screenshot({ path: '/tmp/canvas-debug.png', fullPage: true });
console.log('--- screenshot: /tmp/canvas-debug.png ---');

await browser.close();
