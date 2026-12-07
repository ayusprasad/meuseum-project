const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');
const root = path.resolve(__dirname, '..');
const out = path.join(root, 'docs', 'screenshots');
const question = 'What broader historical events were happening in this culture around the time the object was made?';

async function main() {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch({ headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    for (const [name, viewport] of [['web-answer-desktop', { width: 1440, height: 1000 }], ['web-answer-mobile', { width: 390, height: 844 }]]) {
      const context = await browser.newContext({ viewport });
      const page = await context.newPage();
      await page.goto('http://127.0.0.1:5173/artifact/CMA-139734', { waitUntil: 'networkidle' });
      const allow = page.getByLabel('Allow internet search');
      if (!(await allow.isChecked())) await allow.check();
      await page.getByLabel('Your question', { exact: true }).fill(question);
      await page.getByRole('button', { name: 'Send question' }).click();
      await page.getByText('Searching the web...', { exact: true }).waitFor({ timeout: 60000 });
      await page.screenshot({ path: path.join(out, name.replace('answer', 'searching') + '.png'), fullPage: true });
      const lastAnswer = page.locator('.internet-answer').last();
      await lastAnswer.locator('.internet-badge').waitFor({ state: 'attached', timeout: 120000 });
      await lastAnswer.locator('.score-row').waitFor({ state: 'visible', timeout: 120000 });
      await page.getByText('Internet · 1 source', { exact: true }).waitFor({ timeout: 120000 });
      await page.screenshot({ path: path.join(out, name + '.png'), fullPage: true });
      await page.getByText('How was this checked?', { exact: true }).last().click();
      const source = page.getByRole('link', { name: 'en.wikipedia.org ↗' });
      await source.waitFor({ timeout: 15000 });
      await source.scrollIntoViewIfNeeded();
      if (!(await page.locator('body').evaluate((e) => e.scrollWidth <= window.innerWidth))) throw new Error(`${name}: horizontal overflow`);
      await page.locator('.conversation').screenshot({ path: path.join(out, name + '-sources.png') });
      const answer = (await page.locator('.internet-answer').last().innerText()).replace(/\s+/g, ' ').slice(0, 180);
      console.log(`PASS ${name}: real /api/chat, Internet badge, Wikipedia source, ${answer}`);
      await context.close();
    }
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
