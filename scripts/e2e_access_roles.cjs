const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require('playwright');
const axeSource = fs.readFileSync(path.resolve(__dirname, '../frontend/node_modules/axe-core/axe.min.js'), 'utf8');

async function checkAccessibility(page, label) {
  await page.evaluate(axeSource);
  const result = await page.evaluate(() => axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] }));
  const blocking = result.violations.filter(item => item.impact === 'critical' || item.impact === 'serious');
  assert.equal(blocking.length, 0, label + ' has critical/serious WCAG findings: ' +
    JSON.stringify(blocking.map(item => ({ id: item.id, targets: item.nodes.map(node => node.target) }))));
}

async function runPostRestart(base) {
  const browser = await chromium.launch({ headless: true,
    executablePath: process.env.PW_EXE || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const artifactId = process.env.TEST_UPLOAD_ID;
    const qrPath = process.env.TEST_UPLOAD_QR;
    const guestContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const guest = await guestContext.newPage();
    await new Promise(resolve => setTimeout(resolve, 62000));
    await guest.goto(base + '/');
    await guest.locator('input[type=file][accept*="image/png"]').setInputFiles(qrPath);
    await guest.waitForURL('**/artifact/' + artifactId, { timeout: 20000 });
    await guest.getByRole('heading', { name: /Browser Study Textile/ }).waitFor();
    await guest.locator('#question').fill('What material is this object made from?');
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    const answer = await guest.locator('.bubble.assistant').last().locator('.bubble-text').first().innerText();
    assert.match(answer, /brass|glass/i, 'Post-restart uploaded artifact answer was not grounded');
    await guestContext.close();

    // Verify 401 session expiry handling in browser when session row is removed externally
    const mgrContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const mgr = await mgrContext.newPage();
    await mgr.goto(base + '/login');
    await mgr.locator('#login-name').fill(process.env.TEST_MANAGER_USER);
    await mgr.locator('#login-password').fill(process.env.TEST_MANAGER_PASS);
    await mgr.getByRole('button', { name: 'Sign in' }).click();
    await mgr.waitForURL('**/manager');
    await mgr.getByRole('heading', { name: 'Manager dashboard' }).waitFor();
    if (process.env.TEST_EXPIRE_SIGNAL) fs.writeFileSync(process.env.TEST_EXPIRE_SIGNAL, 'ready');
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline && (!process.env.TEST_EXPIRED_DONE || !fs.existsSync(process.env.TEST_EXPIRED_DONE))) {
      await new Promise(r => setTimeout(r, 150));
    }
    assert.ok(fs.existsSync(process.env.TEST_EXPIRED_DONE), 'Session expiry test signal timed out');
    await mgr.getByRole('button', { name: 'Refresh', exact: true }).click();
    await mgr.getByText('Sign in as a manager to view this dashboard.').waitFor({ timeout: 10000 });
    await mgrContext.close();
    console.log('PASS post-restart QR scan + uploaded artifact chat + 401 session expiry UI recovery');
  } finally {
    await browser.close();
  }
}

async function main() {
  const base = process.env.BASE_URL || 'http://127.0.0.1:5174';
  if (process.argv.includes('--post-restart')) {
    await runPostRestart(base);
    return;
  }
  const browser = await chromium.launch({ headless: true,
    executablePath: process.env.PW_EXE || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const roleQuestion = 'What material is this object made from? Verification ' + process.env.TEST_MANAGER_USER;
    const narrativeQuestion = 'What appears behind Shah Jahan\u2019s nape? Verification ' + process.env.TEST_MANAGER_USER;
    const reviewQuestion = 'Who won the cricket world cup? Verification ' + process.env.TEST_MANAGER_USER;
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
    manager.on('pageerror', err => console.error('PAGEERROR:', err.message));
    await manager.goto(base + '/login');
    await manager.locator('#login-name').waitFor({ timeout: 30000 });
    await checkAccessibility(manager, 'login');
    await manager.locator('#login-name').fill(process.env.TEST_MANAGER_USER);
    await manager.locator('#login-name').focus();
    await manager.keyboard.press('Tab');
    assert.equal(await manager.locator('#login-password').evaluate(node => document.activeElement === node), true);
    await manager.locator('#login-password').fill('incorrect-local-test-password');
    await manager.getByRole('button', { name: 'Sign in' }).click();
    await manager.getByText('Sign-in failed. Check your details or try again later.', { exact: true }).waitFor();
    await manager.locator('#login-password').fill(process.env.TEST_MANAGER_PASS);
    await manager.getByRole('button', { name: 'Sign in' }).click();
    await manager.waitForURL('**/manager');
    await manager.getByRole('heading', { name: 'Manager dashboard' }).waitFor();
    await checkAccessibility(manager, 'manager dashboard');
    await manager.getByRole('button', { name: 'Overview', exact: true }).focus();
    await manager.keyboard.press('Tab');
    assert.equal(await manager.getByRole('button', { name: 'Questions', exact: true }).evaluate(node => document.activeElement === node), true);

    // /setup must show Setup unavailable once manager exists
    const setupCheck = await managerContext.newPage();
    await setupCheck.goto(base + '/setup');
    await setupCheck.getByRole('heading', { name: 'Setup unavailable' }).waitFor();
    await setupCheck.close();

    await manager.getByRole('button', { name: 'Users', exact: true }).click();
    await manager.locator('#new-username').fill(process.env.TEST_CURATOR_USER);
    await manager.locator('#new-display').fill('Browser Curator');
    await manager.locator('#new-user-password').fill(process.env.TEST_CURATOR_PASS);
    await manager.getByRole('button', { name: 'Create account' }).click();
    await manager.getByText('Account created.', { exact: false }).waitFor();
    // Exercise role change, disable/enable, and inline password reset
    const userRow = manager.getByRole('row').filter({ hasText: process.env.TEST_CURATOR_USER });
    await userRow.getByLabel('Role for ' + process.env.TEST_CURATOR_USER).selectOption('AUDIENCE');
    await manager.getByText('Account updated.').waitFor();
    await userRow.getByLabel('Role for ' + process.env.TEST_CURATOR_USER).selectOption('CURATOR');
    await userRow.getByRole('button', { name: 'Disable' }).click();
    await userRow.getByRole('button', { name: 'Enable' }).waitFor();
    await userRow.getByRole('button', { name: 'Enable' }).click();
    await userRow.getByRole('button', { name: 'Disable' }).waitFor();
    await userRow.getByRole('button', { name: 'Reset password' }).click();
    await manager.locator('#reset-user-password').fill(process.env.TEST_CURATOR_RESET_PASS);
    const resetResponse = manager.waitForResponse(response => response.url().includes('/api/manager/users/') && response.request().method() === 'PATCH');
    await manager.getByRole('button', { name: 'Save temporary password' }).click();
    assert.equal((await resetResponse).status(), 200);
    await manager.getByText('Account updated.').waitFor();

    const curatorContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const curator = await curatorContext.newPage();
    await curator.goto(base + '/login');
    await curator.locator('#login-name').fill(process.env.TEST_CURATOR_USER);
    await curator.locator('#login-password').fill(process.env.TEST_CURATOR_RESET_PASS);
    await curator.getByRole('button', { name: 'Sign in' }).click();
    await curator.getByRole('heading', { name: 'Change your password' }).waitFor();
    await curator.locator('#current-password').fill(process.env.TEST_CURATOR_RESET_PASS);
    await curator.locator('#new-password').fill(process.env.TEST_CURATOR_NEW_PASS);
    await curator.getByRole('button', { name: 'Save new password' }).click();
    await curator.waitForURL('**/curator');
    const curatorDenied = await curatorContext.newPage();
    await curatorDenied.goto(base + '/manager');
    assert.equal(await curatorDenied.getByRole('heading', { name: 'Manager dashboard' }).count(), 0);
    await curatorDenied.close();
    await curator.getByRole('link', { name: 'Add a document' }).click();
    await checkAccessibility(curator, 'curator upload');
    await curator.locator('#document-files').focus();
    await curator.keyboard.press('Tab');
    assert.equal(await curator.locator('#upload-question').evaluate(node => document.activeElement === node), true);
    await curator.locator('#document-files').setInputFiles(process.env.TEST_PDF);
    const firstUploadResponse = curator.waitForResponse(response => response.url().includes('/api/upload-events'));
    await curator.getByRole('button', { name: 'Add documents' }).click();
    assert.equal((await firstUploadResponse).status(), 200, 'Initial PDF upload was rejected');
    await curator.locator('.document-results article').first().waitFor({ timeout: 120000 });
    const artifactLink = curator.locator('.document-results a[href^="/artifact/UPL-"]').first();
    let artifactId = await artifactLink.count() ? (await artifactLink.getAttribute('href')).split('/').pop() : null;
    if (!artifactId) {
      assert.match(await curator.locator('.document-results article').first().textContent(), /added|duplicate/i);
      const listed = await curatorContext.request.get(base + '/api/curator/uploads');
      assert.equal(listed.status(), 200);
      artifactId = (await listed.json()).items.find(item => item.filename === path.basename(process.env.TEST_PDF))?.artifact_id;
    }
    assert.match(artifactId || '', /^UPL-\d+$/);
    if (process.env.TEST_UPLOAD_ID_FILE) fs.writeFileSync(process.env.TEST_UPLOAD_ID_FILE, artifactId);
    const variants = JSON.parse(process.env.TEST_VARIANTS || '{}');
    if (variants.renamed) {
      async function checkUpload(files, expectedStatuses) {
        await curator.locator('#document-files').setInputFiles(files);
        const responsePromise = curator.waitForResponse(response => response.url().includes('/api/upload-events'));
        await curator.getByRole('button', { name: 'Add documents' }).click();
        assert.equal((await responsePromise).status(), 200, 'PDF variant upload was rate-limited or rejected');
        await curator.locator('.document-results article').nth(expectedStatuses.length - 1).waitFor({ timeout: 120000 });
        const statuses = await curator.locator('.document-results .document-status').allTextContents();
        assert.deepEqual(statuses.map(value => value.trim()), expectedStatuses);
      }
      await checkUpload([process.env.TEST_PDF], ['duplicate']);
      await checkUpload([variants.renamed, variants.corrupt, variants.spoofed],
        ['duplicate', 'rejected', 'rejected']);
      await checkUpload([variants.edited], ['duplicate']);
      await checkUpload([variants.empty], ['rejected']);
      await checkUpload([variants.encrypted], ['rejected']);
      await curator.locator('#document-files').setInputFiles(variants.oversize);
      const oversizeResponse = curator.waitForResponse(response => response.url().includes('/api/upload-events'));
      await curator.getByRole('button', { name: 'Add documents' }).click();
      assert.equal((await oversizeResponse).status(), 200, 'Oversized PDF request did not reach file validation');
      await curator.locator('.document-results article').first().waitFor({ timeout: 120000 });
      assert.match(await curator.locator('.document-results article').first().textContent(), /rejected.*exceeds|exceeds.*rejected/is);
      console.log('CHECK upload variants passed');
    }
    await curator.goto(base + '/curator');
    await curator.getByText(path.basename(process.env.TEST_PDF)).first().waitFor();
    const pdfHref = await curator.locator('a[href$="/pdf"]').first().getAttribute('href');
    const pdfRes = await curatorContext.request.get(base + pdfHref);
    assert.equal(pdfRes.status(), 200);
    assert.equal((await pdfRes.body()).subarray(0, 5).toString(), '%PDF-');
    await curator.goto(base + '/artifact/CMA-101358');
    await curator.locator('#question').fill(roleQuestion);
    await curator.getByRole('button', { name: 'Send question' }).click();
    await curator.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    const curatorAnswer = await curator.locator('.bubble.assistant').last().locator('.bubble-text').first().innerText();
    await curator.goto(base + '/curator');
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();
    await manager.getByRole('button', { name: 'Documents', exact: true }).click();
    const documentRow = manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Approve' }) }).first();
    await documentRow.getByRole('button', { name: 'Approve' }).click();
    await manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Unpublish' }) }).first().waitFor();
    console.log('CHECK manager approved new artifact');
    const freshGuestContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const freshGuest = await freshGuestContext.newPage();
    await freshGuest.goto(base + '/artifact/' + artifactId);
    await freshGuest.getByRole('heading', { name: /Browser Study Textile/ }).waitFor();
    await freshGuest.locator('#question').fill('What material is this object made from?');
    await freshGuest.getByRole('button', { name: 'Send question' }).click();
    await freshGuest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    const uploadedAnswer = await freshGuest.locator('.bubble.assistant').last().locator('.bubble-text').first().innerText();
    assert.match(uploadedAnswer, /brass|glass/i, 'New artifact material answer is not grounded in its PDF');
    console.log('CHECK fresh guest received artifact answer and scores');
    await freshGuestContext.close();

    const guestContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const guest = await guestContext.newPage();
    await new Promise(resolve => setTimeout(resolve, 62000));
    await guest.goto(base + '/');
    await checkAccessibility(guest, 'guest scanner mobile');
    assert.equal(await guest.getByRole('link', { name: 'Add document' }).count(), 0);
    const guestDenied = await guestContext.newPage();
    await guestDenied.goto(base + '/curator');
    assert.equal(await guestDenied.getByRole('heading', { name: 'My uploads' }).count(), 0);
    await guestDenied.close();
    // Large collection list + search check
    await guest.getByRole('link', { name: /collection/i }).click();
    await guest.waitForURL('**/collection');
    await guest.getByRole('button', { name: 'Show more objects' }).waitFor();
    await guest.locator('#collection-search').fill('Shah Jahan');
    await guest.getByText('CMA-101358').waitFor();
    await guest.goto(base + '/');
    const scanResponse = guest.waitForResponse(response => response.url().includes('/api/match') && response.status() === 200).then(() => Date.now());
    await guest.locator('input[type=file][accept*="image/png"]').setInputFiles(process.env.TEST_QR);
    const scanStart = await scanResponse;
    await guest.waitForURL('**/artifact/CMA-101358');
    await manager.waitForFunction(start => window.__scanEvents.some(event =>
      event.artifact_id === 'CMA-101358' && event.source === 'upload' && event.at >= start - 1000), scanStart, { timeout: 6000 });
    const recordedScans = await manager.evaluate(start => window.__scanEvents.filter(event =>
      event.artifact_id === 'CMA-101358' && event.at >= start - 1000).map(event => event.id), scanStart);
    if (process.env.TEST_SCAN_IDS_FILE) fs.writeFileSync(process.env.TEST_SCAN_IDS_FILE, JSON.stringify(recordedScans));
    const scanMs = await manager.evaluate(start =>
      Math.min(...window.__scanEvents.filter(event => event.artifact_id === 'CMA-101358' &&
        event.source === 'upload' && event.at >= start - 1000).map(event => Math.max(0, event.at - start))), scanStart);
    assert.ok(scanMs <= 2000, 'Live scan feed must update within 2 seconds of the match response; observed ' + scanMs + ' ms');
    await guest.locator('#question').fill(roleQuestion);
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    const guestAnswer = await guest.locator('.bubble.assistant').last().locator('.bubble-text').first().innerText();
    assert.equal(guestAnswer, curatorAnswer, 'Guest and curator answers differ for the same question');
    await guest.route('**/api/feedback', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{"message":"Unavailable"}' }));
    await guest.getByRole('button', { name: 'Mark answer helpful' }).last().click();
    await guest.getByRole('alert').getByText('Could not save your rating. Please try again.').waitFor();
    await guest.unroute('**/api/feedback');
    await guest.getByRole('button', { name: 'Mark answer helpful' }).last().click();
    await guest.getByText('Thanks for your feedback.').last().waitFor();
    // Narrative LLM chat (populates qa_sources, ttft_ms, crag_band, faithfulness, est_accuracy)
    await guest.locator('#question').fill(narrativeQuestion);
    const narrativeChatResponse = guest.waitForResponse(response => response.url().includes('/api/chat'));
    await guest.getByRole('button', { name: 'Send question' }).click();
    assert.equal((await narrativeChatResponse).status(), 200, 'Guest narrative chat was rate-limited or rejected');
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    await guest.locator('#question').fill(reviewQuestion);
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    await guest.getByRole('link', { name: 'Report a problem' }).click();
    const reportText = 'Museum browser role check ' + process.env.TEST_MANAGER_USER;
    await guest.route('**/api/reports', route => route.abort());
    await guest.locator('#report-message').fill(reportText);
    await guest.getByRole('button', { name: 'Send report' }).click();
    await guest.getByText('Your report could not be saved. Please try again.').waitFor();
    await guest.unroute('**/api/reports');
    await guest.getByRole('button', { name: 'Send report' }).click();
    await guest.getByText('Your report is in the museum manager', { exact: false }).waitFor();
    console.log('CHECK guest scan, chat, feedback and report passed');
    const guestOverflow = await guest.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(guestOverflow, false, 'Guest mobile viewport has horizontal overflow');

    // Network failure check on manager dashboard
    await manager.route('**/api/manager/dashboard*', route => route.abort());
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();
    await manager.getByRole('alert').getByText('The dashboard could not load. Check MySQL and try Refresh.').waitFor();
    await manager.unroute('**/api/manager/dashboard*');
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();

    await manager.getByRole('button', { name: 'Overview', exact: true }).click();
    await manager.getByRole('heading', { name: 'Live scan feed' }).waitFor();
    await manager.getByText('CMA-101358').first().waitFor();
    const visitorsCsv = await manager.request.get(base + '/api/manager/export?section=visitors_per_day&period=7d');
    assert.equal(visitorsCsv.status(), 200);
    assert.match(visitorsCsv.headers()['content-type'] || '', /text\/csv/);
    assert.match(await visitorsCsv.text(), /visitors/);
    await manager.getByRole('button', { name: 'Questions', exact: true }).click();
    await manager.getByRole('heading', { name: 'Questions needing review' }).waitFor();
    await manager.getByRole('button', { name: 'Documents', exact: true }).click();
    await manager.getByText(path.basename(process.env.TEST_PDF)).first().waitFor();
    await manager.getByRole('button', { name: 'Reports', exact: true }).click();
    await manager.getByText(reportText).waitFor();
    await manager.getByText('/artifact/CMA-101358', { exact: false }).first().waitFor();
    const reportCard = manager.locator('.report-card').filter({ hasText: reportText }).first();
    await reportCard.locator('select').selectOption('resolved');
    await reportCard.locator('textarea').fill('Verified and resolved');
    await reportCard.getByRole('button', { name: 'Save', exact: true }).click();
    await manager.getByText('Report updated.').waitFor();
    await manager.getByRole('button', { name: 'Users', exact: true }).click();
    await manager.getByRole('heading', { name: 'Recent sign-ins (audit log)' }).waitFor();
    await manager.getByRole('button', { name: 'Ask the dashboard', exact: true }).click();
    await manager.locator('#dashboard-question').fill('How many visitors today?');
    const askResponse = manager.waitForResponse(response => response.url().includes('/api/manager/ask'));
    await manager.getByRole('button', { name: 'Ask', exact: true }).click();
    assert.equal((await askResponse).status(), 503, 'Read-only setup should return a clear 503');
    await manager.getByText('mysql_readonly_setup.ps1', { exact: false }).waitFor();
    await manager.getByRole('button', { name: 'Settings', exact: true }).click();
    await manager.getByRole('heading', { name: 'Site settings' }).waitFor();
    if (process.env.TEST_SETTINGS_EMPTY === '1') {
      const museumName = manager.locator('#museum-name');
      const originalName = await museumName.inputValue();
      await museumName.fill(originalName + ' Browser check');
      let saveResponse = manager.waitForResponse(response => response.url().includes('/api/manager/settings') && response.request().method() === 'PATCH');
      await manager.getByRole('button', { name: 'Save settings' }).click();
      assert.equal((await saveResponse).status(), 200);
      await museumName.fill(originalName);
      saveResponse = manager.waitForResponse(response => response.url().includes('/api/manager/settings') && response.request().method() === 'PATCH');
      await manager.getByRole('button', { name: 'Save settings' }).click();
      assert.equal((await saveResponse).status(), 200);
    }
    await manager.goto(base + '/artifact/CMA-101358');
    // The three browser contexts share the same localhost rate-limit key in this test.
    await new Promise(resolve => setTimeout(resolve, 62000));
    await manager.locator('#question').fill(roleQuestion);
    const managerChatResponse = manager.waitForResponse(response => response.url().includes('/api/chat'));
    await manager.getByRole('button', { name: 'Send question' }).click();
    assert.equal((await managerChatResponse).status(), 200, 'Manager chat request was rate-limited or rejected');
    await manager.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    const managerAnswer = await manager.locator('.bubble.assistant').last().locator('.bubble-text').first().innerText();
    assert.equal(managerAnswer, curatorAnswer, 'Manager and curator answers differ for the same question');
    await manager.goto(base + '/add-document');
    await manager.locator('#document-files').setInputFiles(process.env.TEST_PDF);
    const managerUploadResponse = manager.waitForResponse(response => response.url().includes('/api/upload-events'));
    await manager.getByRole('button', { name: 'Add documents' }).click();
    assert.equal((await managerUploadResponse).status(), 200, 'Manager upload was rejected');
    await manager.locator('.document-results .document-status').getByText('duplicate').waitFor({ timeout: 120000 });
    await manager.goto(base + '/manager');
    await manager.getByRole('heading', { name: 'Manager dashboard' }).waitFor();
    await manager.getByRole('button', { name: 'Questions', exact: true }).click();
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();
    const failedRow = manager.getByRole('row').filter({ hasText: reviewQuestion }).first();
    await failedRow.getByRole('button', { name: 'Mark reviewed' }).click();
    await failedRow.getByRole('button', { name: 'Reviewed' }).waitFor();
    const taskRes = manager.waitForResponse(r => r.url().includes('/api/manager/tasks') && r.request().method() === 'POST');
    await failedRow.getByRole('button', { name: 'Create curator task' }).click();
    assert.equal((await taskRes).status(), 200, 'Create curator task failed');
    await manager.getByText('Curator task created.', { exact: true }).waitFor();
    await manager.getByRole('table', { name: 'Curator evidence tasks' }).getByText(reviewQuestion, { exact: false }).waitFor();
    await manager.locator('#dashboard-period').selectOption('today');
    await manager.locator('#dashboard-period').selectOption('30d');
    await manager.locator('#dashboard-period').selectOption('custom');
    await manager.locator('#dashboard-from').waitFor();
    await manager.locator('#dashboard-period').selectOption('7d');
    const summaryResponse = await manager.request.get(base + '/api/manager/dashboard?period=7d');
    assert.equal(summaryResponse.status(), 200);
    const summary = await summaryResponse.json();
    if (process.env.TEST_DASHBOARD_FILE) fs.writeFileSync(process.env.TEST_DASHBOARD_FILE,
      JSON.stringify({ date_range: summary.date_range, scan_count: summary.scan_count,
        visitors_per_day: summary.visitors_per_day, chatbot: summary.chatbot,
        problem_reports: summary.problem_reports }));
    console.log('PASS manager login/dashboard, curator PDF + variants, fresh guest artifact chat, guest scan/chat/report, manager feed=' + scanMs + 'ms, upload/inbox; dashboard Q&A needs readonly setup');
    await guest.screenshot({ path: path.resolve(__dirname, '../docs/screenshots/access-guest-mobile.png'), fullPage: true });
    await manager.getByRole('button', { name: 'Overview', exact: true }).click();
    await manager.screenshot({ path: path.resolve(__dirname, '../docs/screenshots/access-manager-desktop.png'), fullPage: true });
    await manager.setViewportSize({ width: 390, height: 844 });
    const mgrOverflow = await manager.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(mgrOverflow, false, 'Manager mobile viewport has horizontal overflow');
    await checkAccessibility(manager, 'manager dashboard mobile');
    await manager.screenshot({ path: path.resolve(__dirname, '../docs/screenshots/access-manager-mobile-verified.png') });
    await manager.getByRole('button', { name: 'Log out' }).click();
    await manager.locator('.role-badge').getByText('VISITOR', { exact: true }).waitFor();
  } finally { await browser.close(); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
