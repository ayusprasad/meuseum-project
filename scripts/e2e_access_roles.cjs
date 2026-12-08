const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');

async function main() {
  const base = process.env.BASE_URL || 'http://127.0.0.1:5174';
  const browser = await chromium.launch({ headless: true,
    executablePath: process.env.PW_EXE || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const managerContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    await managerContext.addInitScript(() => {
      window.__scanEvents = [];
      const Native = window.EventSource;
      window.EventSource = class extends Native {
        constructor(url, options) {
          super(url, options);
          this.addEventListener('scan', event => {
            try { window.__scanEvents.push({ at: Date.now(), ...JSON.parse(event.data) }); } catch { /* malformed event */ }
          });
        }
      };
    });
    const manager = await managerContext.newPage();
    await manager.goto(base + '/login');
    await manager.locator('#login-name').fill(process.env.TEST_MANAGER_USER);
    await manager.locator('#login-password').fill(process.env.TEST_MANAGER_PASS);
    await manager.getByRole('button', { name: 'Sign in' }).click();
    await manager.waitForURL('**/manager');
    await manager.getByRole('heading', { name: 'Manager dashboard' }).waitFor();
    await manager.getByRole('button', { name: 'Users', exact: true }).click();
    await manager.locator('#new-username').fill(process.env.TEST_CURATOR_USER);
    await manager.locator('#new-display').fill('Browser Curator');
    await manager.locator('#new-user-password').fill(process.env.TEST_CURATOR_PASS);
    await manager.getByRole('button', { name: 'Create account' }).click();
    await manager.getByText('Account created.', { exact: false }).waitFor();

    const curatorContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const curator = await curatorContext.newPage();
    await curator.goto(base + '/login');
    await curator.locator('#login-name').fill(process.env.TEST_CURATOR_USER);
    await curator.locator('#login-password').fill(process.env.TEST_CURATOR_PASS);
    await curator.getByRole('button', { name: 'Sign in' }).click();
    await curator.getByRole('heading', { name: 'Change your password' }).waitFor();
    await curator.locator('#current-password').fill(process.env.TEST_CURATOR_PASS);
    await curator.locator('#new-password').fill(process.env.TEST_CURATOR_NEW_PASS);
    await curator.getByRole('button', { name: 'Save new password' }).click();
    await curator.waitForURL('**/curator');
    await curator.getByRole('link', { name: 'Add a document' }).click();
    await curator.locator('#document-files').setInputFiles(process.env.TEST_PDF);
    await curator.getByRole('button', { name: 'Add documents' }).click();
    await curator.locator('.document-results article').first().waitFor({ timeout: 120000 });
    const artifactLink = curator.locator('.document-results a[href^="/artifact/UPL-"]').first();
    const artifactId = await artifactLink.count() ? (await artifactLink.getAttribute('href')).split('/').pop() : null;
    if (!artifactId) assert.match(await curator.locator('.document-results article').first().textContent(), /duplicate/i);
    await curator.goto(base + '/curator');
    await curator.getByText(path.basename(process.env.TEST_PDF)).waitFor();

    const guestContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const guest = await guestContext.newPage();
    await guest.goto(base + '/');
    assert.equal(await guest.getByRole('link', { name: 'Add document' }).count(), 0);
    const scanStart = Date.now();
    await guest.locator('input[type=file][accept*="image/png"]').setInputFiles(process.env.TEST_QR);
    await guest.waitForURL('**/artifact/CMA-101358');
    await manager.waitForFunction(start => window.__scanEvents.some(event =>
      event.artifact_id === 'CMA-101358' && event.source === 'upload' && event.at >= start), scanStart, { timeout: 2000 });
    const scanMs = await manager.evaluate(start =>
      Math.min(...window.__scanEvents.filter(event => event.artifact_id === 'CMA-101358' &&
        event.source === 'upload' && event.at >= start).map(event => event.at - start)), scanStart);
    assert.ok(scanMs <= 2000, 'Live scan feed must update within 2 seconds');
    await guest.locator('#question').fill('What material is this object made from?');
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    await guest.getByRole('link', { name: 'Report a problem' }).click();
    const reportText = 'Museum browser role check ' + process.env.TEST_MANAGER_USER;
    await guest.locator('#report-message').fill(reportText);
    await guest.getByRole('button', { name: 'Send report' }).click();
    await guest.getByText('Your report is in the museum manager', { exact: false }).waitFor();
    const guestOverflow = await guest.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(guestOverflow, false, 'Guest mobile viewport has horizontal overflow');

    await manager.getByRole('button', { name: 'Overview', exact: true }).click();
    await manager.getByRole('heading', { name: 'Live scan feed' }).waitFor();
    await manager.getByText('CMA-101358').first().waitFor();
    await manager.getByRole('button', { name: 'Documents', exact: true }).click();
    await manager.getByText(path.basename(process.env.TEST_PDF)).first().waitFor();
    await manager.getByRole('button', { name: 'Reports', exact: true }).click();
    await manager.getByText(reportText).waitFor();
    await manager.getByText('/artifact/CMA-101358', { exact: false }).first().waitFor();
    await manager.getByRole('button', { name: 'Users', exact: true }).click();
    await manager.getByRole('heading', { name: 'Recent sign-ins (audit log)' }).waitFor();
    await manager.getByRole('button', { name: 'Ask the dashboard', exact: true }).click();
    await manager.locator('#dashboard-question').fill('How many visitors today?');
    await manager.getByRole('button', { name: 'Ask', exact: true }).click();
    await manager.getByText('read-only database account may need setup', { exact: false }).waitFor();
    console.log('PASS manager login/dashboard, curator PDF check, guest scan/chat/report, manager feed=' + scanMs + 'ms, upload/inbox; dashboard Q&A needs readonly setup; new_artifact=' + Boolean(artifactId));
    await guest.screenshot({ path: path.resolve(__dirname, '../docs/screenshots/access-guest-mobile.png'), fullPage: true });
    await manager.getByRole('button', { name: 'Overview', exact: true }).click();
    await manager.screenshot({ path: path.resolve(__dirname, '../docs/screenshots/access-manager-desktop.png'), fullPage: true });
    await manager.setViewportSize({ width: 390, height: 844 });
    const mgrOverflow = await manager.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(mgrOverflow, false, 'Manager mobile viewport has horizontal overflow');
    await manager.screenshot({ path: path.resolve(__dirname, '../docs/screenshots/access-manager-mobile.png') });
  } finally { await browser.close(); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
