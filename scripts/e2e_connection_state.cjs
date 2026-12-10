const { chromium } = require('../frontend/node_modules/playwright');
const fs = require('fs');

async function main() {
  const baseUrl = process.argv[2] || 'http://127.0.0.1:5174';
  const chromePath = process.env.CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  const launchOptions = { headless: true };
  if (fs.existsSync(chromePath)) launchOptions.executablePath = chromePath;
  const browser = await chromium.launch(launchOptions);
  const page = await browser.newPage();
  const artifactFailures = [];
  page.on('requestfailed', (request) => {
    if (request.url().includes('/api/artifacts/WAM-34052')) artifactFailures.push(request.url());
  });
  await page.route('**/api/artifacts/WAM-34052*', (route) => route.abort('failed'));
  try {
    await page.goto(`${baseUrl}/artifact/WAM-34052`, { waitUntil: 'domcontentloaded' });
    await page.getByText('Could not load this artifact. Check the connection and try again.').waitFor({ timeout: 15000 });
    const bannerText = await page.locator('.status-banner').innerText().catch(() => '');
    if (/unreachable/i.test(bannerText)) throw new Error(`False server-down banner shown: ${bannerText}`);
    const bodyText = await page.locator('body').innerText();
    if (bodyText.includes('Failed to fetch')) throw new Error('Raw browser network error leaked into the UI');
    if (!artifactFailures.length) throw new Error('The artifact request failure was not observed');
    console.log(JSON.stringify({ result: 'pass', artifact_request_failed: true, health_endpoint_available: true,
      false_unreachable_banner: false, raw_fetch_error_visible: false }));
  } finally {
    await browser.close();
  }

  const recoveryBrowser = await chromium.launch(launchOptions);
  const recoveryPage = await recoveryBrowser.newPage();
  let healthFailures = 0;
  await recoveryPage.route('**/api/health', (route) => {
    if (++healthFailures <= 2) return route.abort('failed');
    return route.continue();
  });
  try {
    await recoveryPage.goto(`${baseUrl}/`, { waitUntil: 'domcontentloaded' });
    await recoveryPage.getByText('The guide server is unreachable after repeated failed health checks.').waitFor({ timeout: 10000 });
    await recoveryPage.locator('.status-banner').waitFor({ state: 'hidden', timeout: 12000 });
    console.log(JSON.stringify({ result: 'pass', failed_health_checks: healthFailures,
      unreachable_after_repeated_failures: true, recovered_without_reload: true }));
  } finally {
    await recoveryBrowser.close();
  }
}

main().catch((error) => {
  console.error(error.message || String(error));
  process.exitCode = 1;
});
