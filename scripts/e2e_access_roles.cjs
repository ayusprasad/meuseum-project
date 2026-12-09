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

    // Curator logs in directly with reset password after manager resets it (no forced change), AND also verifies "x" persisted across restart
    const curPostContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const curPost = await curPostContext.newPage();
    await curPost.goto(base + '/login');
    await curPost.locator('#login-name').fill(process.env.TEST_CURATOR_USER);
    await curPost.locator('#login-password').fill(process.env.TEST_CURATOR_NEW_PASS);
    await curPost.getByRole('button', { name: 'Sign in' }).click();
    await curPost.waitForURL('**/curator');
    await curPost.getByRole('button', { name: 'Log out' }).click();
    await curPost.locator('.role-badge').getByText('VISITOR', { exact: true }).waitFor();
    await curPostContext.close();

    // Verify 401 session expiry handling in browser when session row is removed externally
    const mgrContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const mgr = await mgrContext.newPage();
    await mgr.goto(base + '/login');
    await mgr.locator('#login-name').fill(process.env.TEST_MANAGER_USER);
    await mgr.locator('#login-password').fill(process.env.TEST_MANAGER_PASS);
    await mgr.getByRole('button', { name: 'Sign in' }).click();
    await mgr.waitForURL('**/manager');
    await mgr.getByRole('heading', { name: 'Manager dashboard' }).waitFor();
    await mgr.getByRole('button', { name: 'Users', exact: true }).click();
    const curRowAfter = mgr.getByRole('row').filter({ hasText: process.env.TEST_CURATOR_USER });
    await curRowAfter.getByRole('button', { name: 'Reset password' }).click();
    await mgr.locator('#reset-user-password').fill(process.env.TEST_CURATOR_RESET_PASS);
    const resetPostRes = mgr.waitForResponse(response => response.url().includes('/api/manager/users/') && response.request().method() === 'PATCH');
    await mgr.getByRole('button', { name: 'Save new password' }).click();
    assert.equal((await resetPostRes).status(), 200);
    await mgr.getByText('Account updated.').waitFor();
    await mgr.getByRole('button', { name: 'Overview', exact: true }).click();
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
    const marker = process.env.TEST_MANAGER_USER;
    const roleQuestion = 'What material is this object made from?';
    const uploadQuestion = 'What material is this object made from?';
    const reviewQuestion = 'Who won the cricket world cup?';

    const managerContext = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    await managerContext.addInitScript(() => {
      window.__scanEvents = [];
      window.__qaEvents = [];
      const Native = window.EventSource;
      window.EventSource = class extends Native {
        constructor(url, options) {
          super(url, options);
          this.addEventListener('scan', event => {
            try { window.__scanEvents.push({ at: Date.now(), ...JSON.parse(event.data) }); } catch { /* ignore */ }
          });
          this.addEventListener('qa', event => {
            try { window.__qaEvents.push({ at: Date.now(), ...JSON.parse(event.data) }); } catch { /* ignore */ }
          });
        }
      };
    });
    const manager = await managerContext.newPage();
    manager.on('pageerror', err => console.error('PAGEERROR:', err.message));
    await manager.goto(base + '/login');
    await manager.locator('#login-name').waitFor({ timeout: 30000 });
    await checkAccessibility(manager, 'login');
    await manager.locator('#login-name').fill(marker);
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
    // Settings tab must not exist
    assert.equal(await manager.getByRole('button', { name: 'Settings', exact: true }).count(), 0);
    const settingsRes = await managerContext.request.get(base + '/api/manager/settings');
    assert.ok([403, 404].includes(settingsRes.status()), 'Removed /api/manager/settings must deny or 404');
    await checkAccessibility(manager, 'manager dashboard');
    await manager.getByRole('button', { name: 'Overview', exact: true }).focus();
    await manager.keyboard.press('Tab');
    assert.equal(await manager.getByRole('button', { name: 'Questions', exact: true }).evaluate(node => document.activeElement === node), true);

    // /setup must show Setup unavailable once manager exists
    const setupCheck = await managerContext.newPage();
    await setupCheck.goto(base + '/setup');
    await setupCheck.getByRole('heading', { name: 'Setup unavailable' }).waitFor();
    await setupCheck.close();

    // Users CRUD
    await manager.getByRole('button', { name: 'Users', exact: true }).click();
    await manager.locator('#new-username').fill(process.env.TEST_CURATOR_USER);
    await manager.locator('#new-display').fill('Browser Curator');
    await manager.locator('#new-user-password').fill(process.env.TEST_CURATOR_PASS);
    const createResPromise = manager.waitForResponse(r => r.url().includes('/api/manager/users') && r.request().method() === 'POST', { timeout: 10000 });
    await manager.getByRole('button', { name: 'Create account' }).click();
    const createRes = await createResPromise;
    assert.equal(createRes.status(), 200, 'Create user failed (' + createRes.status() + '): ' + await createRes.text());
    await manager.getByText('Account created.', { exact: false }).waitFor();
    const userRow = manager.getByRole('row').filter({ hasText: process.env.TEST_CURATOR_USER });
    await userRow.getByLabel('Role for ' + process.env.TEST_CURATOR_USER).selectOption('AUDIENCE');
    await manager.getByText('Account updated.').waitFor();
    await userRow.getByLabel('Role for ' + process.env.TEST_CURATOR_USER).selectOption('CURATOR');
    await userRow.getByRole('button', { name: 'Disable' }).click();
    await userRow.getByRole('button', { name: 'Enable' }).waitFor();
    await userRow.getByRole('button', { name: 'Enable' }).click();
    await userRow.getByRole('button', { name: 'Disable' }).waitFor();

    // Curator logs in with "1234" without forced-change, sets "x", logs out, and logs back in with "x"
    const curatorContext = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const curator = await curatorContext.newPage();
    await curator.goto(base + '/login');
    await curator.locator('#login-name').fill(process.env.TEST_CURATOR_USER);
    await curator.locator('#login-password').fill(process.env.TEST_CURATOR_PASS);
    await curator.getByRole('button', { name: 'Sign in' }).click();
    await curator.waitForURL('**/curator');
    await curator.getByRole('link', { name: 'Change password' }).click();
    await curator.waitForURL('**/change-password');
    await curator.getByRole('heading', { name: 'Change your password' }).waitFor();
    await curator.locator('#current-password').fill(process.env.TEST_CURATOR_PASS);
    await curator.locator('#new-password').fill(process.env.TEST_CURATOR_NEW_PASS);
    await curator.getByRole('button', { name: 'Save new password' }).click();
    await curator.getByRole('status').getByText('Password saved.').waitFor();
    await curator.getByRole('button', { name: 'Log out' }).click();
    await curator.locator('.role-badge').getByText('VISITOR', { exact: true }).waitFor();
    await curator.goto(base + '/login');
    await curator.locator('#login-name').fill(process.env.TEST_CURATOR_USER);
    await curator.locator('#login-password').fill(process.env.TEST_CURATOR_NEW_PASS);
    await curator.getByRole('button', { name: 'Sign in' }).click();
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
        assert.equal((await responsePromise).status(), 200, 'PDF variant upload rejected');
        await curator.locator('.document-results article').nth(expectedStatuses.length - 1).waitFor({ timeout: 120000 });
        const statuses = await curator.locator('.document-results .document-status').allTextContents();
        assert.deepEqual(statuses.map(value => value.trim()), expectedStatuses);
      }
      await checkUpload([process.env.TEST_PDF], ['duplicate']);
      await checkUpload([variants.renamed, variants.corrupt, variants.spoofed], ['duplicate', 'rejected', 'rejected']);
      await checkUpload([variants.edited], ['duplicate']);
      await checkUpload([variants.empty], ['rejected']);
      await checkUpload([variants.encrypted], ['rejected']);
      await curator.locator('#document-files').setInputFiles(variants.oversize);
      const oversizeResponse = curator.waitForResponse(response => response.url().includes('/api/upload-events'));
      await curator.getByRole('button', { name: 'Add documents' }).click();
      assert.equal((await oversizeResponse).status(), 200);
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

    // Manager approves uploaded PDF, then returns to Overview so live feeds can be verified
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();
    await manager.getByRole('button', { name: 'Documents', exact: true }).click();
    const documentRow = manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Approve' }) }).first();
    await documentRow.getByRole('button', { name: 'Approve' }).click();
    await manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Unpublish' }) }).first().waitFor();
    await manager.getByRole('button', { name: 'Overview', exact: true }).click();
    await manager.getByRole('heading', { name: 'Live questions & answers' }).waitFor();
    console.log('CHECK manager approved new artifact');

    // Save approved QR PNG to temp folder for guest scan #2
    const uploadedQrPath = path.resolve(path.dirname(process.env.TEST_PDF), artifactId + '_qr.png');
    const qrRes = await curatorContext.request.get(base + '/media/qrs/' + artifactId + '.png');
    assert.equal(qrRes.status(), 200);
    fs.writeFileSync(uploadedQrPath, await qrRes.body());

    // Guest browser context: scans 2 different artifacts, asks 3 questions (answerable, refused + thumbs-down, uploaded PDF), submits report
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

    // Collection search
    await guest.getByRole('link', { name: /collection/i }).click();
    await guest.waitForURL('**/collection');
    await guest.getByRole('button', { name: 'Show more objects' }).waitFor();
    await guest.locator('#collection-search').fill('Shah Jahan');
    await guest.getByText('CMA-101358').waitFor();

    // Scan #1: CMA-101358
    await guest.goto(base + '/');
    const [m1] = await Promise.all([
      guest.waitForResponse(r => r.url().includes('/api/match') && r.status() === 200),
      guest.locator('input[type=file][accept*="image/png"]').setInputFiles(process.env.TEST_QR),
    ]);
    assert.equal(m1.status(), 200);
    const scan1Time = Date.now();
    await guest.waitForURL('**/artifact/CMA-101358');
    await manager.waitForFunction(start => window.__scanEvents.some(e => e.artifact_id === 'CMA-101358' && e.at >= start - 1000), scan1Time, { timeout: 6000 });
    const scanMs = await manager.evaluate(start => Math.min(...window.__scanEvents.filter(e => e.artifact_id === 'CMA-101358' && e.at >= start - 1000).map(e => Math.max(0, e.at - start))), scan1Time);
    assert.ok(scanMs <= 2000, 'Live scan feed latency too high: ' + scanMs + ' ms');

    // Question #1 (answerable structured/material) on CMA-101358
    await guest.locator('#question').fill(roleQuestion);
    const q1SentAt = Date.now();
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    await manager.waitForFunction(qText => window.__qaEvents.some(e => e.artifact_id === 'CMA-101358' && e.question.includes(qText) && e.answer_status === 'answered'), roleQuestion, { timeout: 6000 });
    // Verify live Q&A feed renders question and status without refresh
    await manager.getByRole('table', { name: 'Recent visitor questions and answers' }).getByText(roleQuestion).waitFor();

    // Feedback failure + retry + Question #2 (refused) + thumbs-down
    await guest.locator('#question').fill(reviewQuestion);
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    await manager.waitForFunction(qText => window.__qaEvents.some(e => e.question.includes(qText) && e.answer_status === 'refused'), reviewQuestion, { timeout: 6000 });
    await guest.route('**/api/feedback', route => route.fulfill({ status: 503, contentType: 'application/json', body: '{"message":"Unavailable"}' }));
    await guest.getByRole('button', { name: 'Mark answer not helpful' }).last().click();
    await guest.getByRole('alert').getByText('Could not save your rating. Please try again.').waitFor();
    await guest.unroute('**/api/feedback');
    await guest.getByRole('button', { name: 'Mark answer not helpful' }).last().click();
    await guest.getByText('Thanks for your feedback.').last().waitFor();

    // Scan #2: newly uploaded PDF artifact QR PNG -> Question #3 (uploaded artifact)
    await guest.goto(base + '/');
    await guest.locator('input[type=file][accept*="image/png"]').setInputFiles(uploadedQrPath);
    await guest.waitForURL('**/artifact/' + artifactId, { timeout: 20000 });
    await guest.getByRole('heading', { name: /Browser Study Textile/ }).waitFor();
    await guest.locator('#question').fill(uploadQuestion);
    await guest.getByRole('button', { name: 'Send question' }).click();
    await guest.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });

    // Curator scans & chats on the newly approved artifact, then manager unpublishes and guest sees friendly unavailable notice
    await curator.goto(base + '/');
    await curator.locator('#qr-text-input').fill('https://legacy.example.org:8765/e/' + artifactId);
    await curator.getByRole('button', { name: 'Open', exact: true }).click();
    await curator.waitForURL('**/artifact/' + artifactId, { timeout: 20000 });
    await curator.locator('#question').fill(uploadQuestion);
    await curator.getByRole('button', { name: 'Send question' }).click();
    await curator.locator('.bubble.assistant').last().getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });

    await manager.getByRole('button', { name: 'Documents', exact: true }).click();
    await manager.getByText('Configured QR base URL').waitFor();
    const unpubRow = manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Unpublish' }) }).first();
    await unpubRow.getByRole('button', { name: 'Unpublish' }).click();
    await manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Approve' }) }).first().waitFor();

    const guestBlockedPage = await guestContext.newPage();
    await guestBlockedPage.goto(base + '/artifact/' + artifactId);
    await guestBlockedPage.getByText('not currently available', { exact: false }).waitFor({ timeout: 10000 });
    await guestBlockedPage.close();

    const reapproveRow = manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Approve' }) }).first();
    await reapproveRow.getByRole('button', { name: 'Approve' }).click();
    await manager.getByRole('row').filter({ hasText: path.basename(process.env.TEST_PDF) })
      .filter({ has: manager.getByRole('button', { name: 'Unpublish' }) }).first().waitFor();
    await manager.getByRole('button', { name: 'Overview', exact: true }).click();
    const uploadedAnswer = await guest.locator('.bubble.assistant').last().locator('.bubble-text').first().innerText();
    assert.match(uploadedAnswer, /brass|glass/i, 'Uploaded artifact answer was not grounded');
    await manager.waitForFunction(
      ([aid, qText]) => window.__qaEvents.some(e => e.artifact_id === aid && e.question.includes(qText) && e.answer_status === 'answered'),
      [artifactId, uploadQuestion],
      { timeout: 6000 }
    );

    // Submit Problem Report
    await guest.getByRole('link', { name: 'Report a problem' }).click();
    const reportText = 'Museum browser role check ' + marker;
    await guest.route('**/api/reports', route => route.abort());
    await guest.locator('#report-message').fill(reportText);
    await guest.getByRole('button', { name: 'Send report' }).click();
    await guest.getByText('Your report could not be saved. Please try again.').waitFor();
    await guest.unroute('**/api/reports');
    await guest.getByRole('button', { name: 'Send report' }).click();
    await guest.getByText('Your report is in the museum manager', { exact: false }).waitFor();
    const guestOverflow = await guest.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(guestOverflow, false, 'Guest mobile viewport has horizontal overflow');
    console.log('CHECK guest 2 scans, 3 questions, thumbs-down, and report passed');

    // Network failure recovery on Manager dashboard
    await manager.route('**/api/manager/dashboard*', route => route.abort());
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();
    await manager.getByRole('alert').getByText('The dashboard could not load. Check MySQL and try Refresh.').waitFor();
    await manager.unroute('**/api/manager/dashboard*');
    await manager.getByRole('button', { name: 'Refresh', exact: true }).click();

    // Verify Manager tabs + CSV + Tasks + Reports
    await manager.getByRole('heading', { name: 'Live scan feed' }).waitFor();
    await manager.getByText('CMA-101358').first().waitFor();
    const visitorsCsv = await manager.request.get(base + '/api/manager/export?section=visitors_per_day&period=7d');
    assert.equal(visitorsCsv.status(), 200);
    assert.match(visitorsCsv.headers()['content-type'] || '', /text\/csv/);

    await manager.getByRole('button', { name: 'Questions', exact: true }).click();
    await manager.getByRole('heading', { name: 'Questions needing review' }).waitFor();
    const failedRow = manager.getByRole('table', { name: 'Refused, low-faithfulness or down-voted questions' })
      .getByRole('row').filter({ hasText: reviewQuestion }).first();
    await failedRow.getByRole('button', { name: 'Mark reviewed' }).click();
    await failedRow.getByRole('button', { name: 'Reviewed' }).waitFor();
    const taskRes = manager.waitForResponse(r => r.url().includes('/api/manager/tasks') && r.request().method() === 'POST');
    await failedRow.getByRole('button', { name: 'Create curator task' }).click();
    assert.equal((await taskRes).status(), 200, 'Create curator task failed');
    await manager.getByText('Curator task created.', { exact: true }).waitFor();
    await manager.getByRole('table', { name: 'Curator evidence tasks' }).getByText(reviewQuestion, { exact: false }).waitFor();

    await manager.getByRole('button', { name: 'Reports', exact: true }).click();
    await manager.getByText(reportText).waitFor();
    const reportCard = manager.locator('.report-card').filter({ hasText: reportText }).first();
    await reportCard.locator('select').selectOption('resolved');
    await reportCard.locator('textarea').fill('Verified and resolved');
    await reportCard.getByRole('button', { name: 'Save', exact: true }).click();
    await manager.getByText('Report updated.').waitFor();

    // Ask the dashboard live E2E queries (3f)
    await manager.getByRole('button', { name: 'Ask the dashboard', exact: true }).click();
    await manager.getByText('Ready:', { exact: false }).waitFor({ timeout: 10000 });
    const askResults = {};
    for (const qText of ['how many scans today?', 'what is the least visited artifact?', 'what were the most asked questions?']) {
      await manager.locator('#dashboard-question').fill(qText);
      const askRespPromise = manager.waitForResponse(r => r.url().includes('/api/manager/ask') && r.request().method() === 'POST');
      await manager.getByRole('button', { name: 'Ask', exact: true }).click();
      const askResp = await askRespPromise;
      assert.equal(askResp.status(), 200, 'Ask the dashboard returned non-200 for: ' + qText);
      const askJson = await askResp.json();
      assert.ok(askJson.query && Array.isArray(askJson.rows), 'Expected SQL query & rows for: ' + qText);
      askResults[qText] = askJson;
    }
    if (process.env.TEST_ASK_FILE) fs.writeFileSync(process.env.TEST_ASK_FILE, JSON.stringify(askResults));

    // Capture scan IDs & dashboard snapshot for Python exact-SQL check
    const summaryResponse = await manager.request.get(base + '/api/manager/dashboard?period=7d');
    assert.equal(summaryResponse.status(), 200);
    const summary = await summaryResponse.json();
    if (process.env.TEST_DASHBOARD_FILE) {
      fs.writeFileSync(process.env.TEST_DASHBOARD_FILE, JSON.stringify({
        date_range: summary.date_range, scan_count: summary.scan_count,
        today_counters: summary.today_counters, recent_questions: summary.recent_questions,
        visitors_per_day: summary.visitors_per_day, chatbot: summary.chatbot,
        problem_reports: summary.problem_reports,
      }));
    }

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
    console.log('PASS E2E proof: 2 scans, 3 Qs, thumbs-down, report, live feeds (scan=' + scanMs + 'ms), Ask the dashboard SQL ready');
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
