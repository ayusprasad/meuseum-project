const assert = require('assert');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const BASE_URL = process.env.BASE_URL || 'http://localhost:5173';
const OUT_DIR = path.resolve(__dirname, '..', 'docs', 'screenshots', 'final');
fs.mkdirSync(OUT_DIR, { recursive: true });
const axeSource = fs.readFileSync(
  path.resolve(__dirname, '..', 'frontend', 'node_modules', 'axe-core', 'axe.min.js'),
  'utf8'
);

function attachErrorCollector(page, allowedHttpErrorPaths = []) {
  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];
  page.on('console', (msg) => {
    const type = msg.type();
    const txt = msg.text();
    if (type === 'error') {
      const ignored = allowedHttpErrorPaths.some((p) => txt.includes(p)) || txt.includes('Failed to load resource');
      if (!ignored) consoleErrors.push(txt);
    } else if (type === 'warning' && txt.toLowerCase().includes('react')) {
      consoleErrors.push(`warning: ${txt}`);
    }
  });
  page.on('pageerror', (err) => pageErrors.push(String(err)));
  page.on('requestfailed', (req) => {
    const u = req.url();
    const errText = req.failure()?.errorText || '';
    if (errText.includes('ERR_ABORTED') || errText.includes('net::ERR_FAILED')) return;
    if (!allowedHttpErrorPaths.some((p) => u.includes(p))) failedRequests.push(`${u}: ${errText}`);
  });
  return { consoleErrors, pageErrors, failedRequests };
}

async function waitForPageSettled(page) {
  await page.waitForLoadState('networkidle').catch(() => {});
  await page.waitForTimeout(250);
}

async function runAxe(page, label) {
  await page.evaluate(axeSource);
  const res = await page.evaluate(() => axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] }));
  const blocking = res.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious');
  if (blocking.length) {
    console.error(`AXE BLOCKING VIOLATIONS [${label}]:`, JSON.stringify(blocking.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.map((n) => n.target) })), null, 2));
  }
  assert.strictEqual(blocking.length, 0, `Expected 0 critical/serious axe violations on ${label}, got ${blocking.length}`);
  return { label, criticalSerious: blocking.length, other: res.violations.length - blocking.length };
}

async function run() {
  const browser = await chromium.launch({
    executablePath: process.env.PW_EXE || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    headless: true,
    args: ['--no-sandbox', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
  });
  const axeSummary = [];

  try {
    // 1. Unknown route & ErrorBoundary & Hard refresh
    {
      const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 } });
      const page = await ctx.newPage();
      const errs = attachErrorCollector(page);
      await page.goto(`${BASE_URL}/no-such-route`, { waitUntil: 'networkidle' });
      await page.waitForSelector('text=Page not found');
      await page.click('text=Scan an artifact');
      await page.waitForSelector('text=Scan an artifact');

      // Hard refresh on artifact page
      await page.goto(`${BASE_URL}/artifact/CMA-101358`, { waitUntil: 'networkidle' });
      await page.waitForSelector('h1:has-text("Shah Jahan")');
      await page.reload({ waitUntil: 'networkidle' });
      await page.waitForSelector('h1:has-text("Shah Jahan")');
      const imgLoaded = await page.evaluate(() => {
        const img = document.querySelector('.art-image img');
        return Boolean(img && img.complete && img.naturalWidth > 0);
      });
      assert.strictEqual(imgLoaded, true, 'Artifact image must load cleanly after hard refresh');

      // Unknown artifact ID -> empty alert, no crash
      await page.goto(`${BASE_URL}/artifact/DOES-NOT-EXIST-999`, { waitUntil: 'networkidle' });
      await page.waitForSelector('.empty[role="alert"]');
      await ctx.close();
    }

    // 2. ErrorBoundary recovery on malformed artifact payload
    {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
      const page = await ctx.newPage();
      // Suppress expected React error boundary console noise on this test only
      await page.route('**/api/artifacts/BROKEN-PAYLOAD', (route) =>
        route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'BROKEN-PAYLOAD', name: 'Broken', details: null, summary: '', suggested_questions: [], image_url: '', qr_url: '' }) })
      );
      await page.goto(`${BASE_URL}/artifact/BROKEN-PAYLOAD`, { waitUntil: 'domcontentloaded' });
      await page.waitForSelector('.error-boundary h1:has-text("Something went wrong")');
      await page.click('.error-boundary a:has-text("Scan another artifact")');
      await page.waitForSelector('h2:has-text("Scan an artifact")');
      await ctx.close();
    }

    // 3. Backend-down banner + Retry recovery + offline/online events
    {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
      const page = await ctx.newPage();
      let failApi = true;
      await page.route('**/api/artifacts/CMA-101358', (route) => {
        if (failApi) return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ message: 'Guide unavailable' }) });
        return route.continue();
      });
      await page.route('**/api/health', (route) => {
        if (failApi) return route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
        return route.continue();
      });
      await page.goto(`${BASE_URL}/artifact/CMA-101358`, { waitUntil: 'domcontentloaded' });
      await page.waitForSelector('.status-banner[role="alert"]');
      failApi = false;
      await page.click('.banner-retry');
      await page.waitForSelector('.status-banner', { state: 'detached', timeout: 8000 });

      await page.evaluate(() => window.dispatchEvent(new Event('offline')));
      await page.waitForSelector('.status-banner:has-text("offline")');
      await page.evaluate(() => window.dispatchEvent(new Event('online')));
      await page.waitForSelector('.status-banner', { state: 'detached', timeout: 8000 });
      await ctx.close();
    }

    // 4. SSE mid-stream interruption + retry without duplication + Stop generating + XSS safety
    {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
      const page = await ctx.newPage();
      const errs = attachErrorCollector(page);
      let chatAttempt = 0;
      await page.route('**/api/chat', async (route) => {
        chatAttempt++;
        if (chatAttempt === 1) {
          // Abrupt end without event: done
          await route.fulfill({
            status: 200,
            headers: { 'Content-Type': 'text/event-stream' },
            body: 'event: token\ndata: "Partial text "\n\n',
          });
          return;
        }
        if (chatAttempt === 2) {
          // Clean recovery + XSS payload check
          const payload = '<script>window.__xss=1</script> Painted under [bad](javascript:alert(1)) Shah Jahan [ref](https://example.org/museum).';
          const pipeline = {
            path: 'corrective_rag_local',
            vector_db: { queried: true, chunk_ids: ['c1'], pages: [1] },
            llm: { used: true, model: 'museum-guide:1.5b', prompt_tokens: 10, output_tokens: 12 },
            web: { used: false, urls: [] },
            integrity: { passed: true, checks: [{ name: 'citation_alignment', ok: true }] },
          };
          const scores = {
            status: 'ready',
            method: 'lexical_entity_v1',
            calibrated: false,
            faithfulness: 95,
            estimated_accuracy: 92,
            refusal: { refused: false, reason_code: null },
            unsupported_claims: [],
            sentence_support: [{ sentence: payload, supported: true, lexical_overlap: 0.9, missing_entities: [] }],
            sources: { museum: [1], web: [], structured: true },
          };
          const body =
            'event: status\ndata: {"branch":"queued","position":1}\n\n' +
            `event: token\ndata: ${JSON.stringify(payload)}\n\n` +
            `event: done\ndata: ${JSON.stringify({ pipeline, groundedness: { ok: true } })}\n\n` +
            `event: scores\ndata: ${JSON.stringify(scores)}\n\n`;
          await route.fulfill({ status: 200, headers: { 'Content-Type': 'text/event-stream' }, body });
          return;
        }
        // Attempt 3: aborted intentionally via Stop button
        await new Promise((r) => setTimeout(r, 1500));
        await route.fulfill({ status: 200, headers: { 'Content-Type': 'text/event-stream' }, body: 'event: done\ndata: {}\n\n' });
      });

      await page.goto(`${BASE_URL}/artifact/CMA-101358`, { waitUntil: 'networkidle' });
      await page.waitForSelector('#question');
      await page.fill('#question', 'Who painted this?');
      await page.click('.send-button');
      await page.waitForSelector('.retry');
      assert.strictEqual(await page.locator('.bubble.user').count(), 1);
      assert.strictEqual(await page.locator('.bubble.assistant').count(), 2);

      // Retry without duplicating user or assistant bubbles
      await page.click('.retry');
      await page.waitForSelector('.retry', { state: 'detached' });
      await page.waitForSelector('text=Faithfulness (automatic check)');
      assert.strictEqual(await page.locator('.bubble.user').count(), 1, 'Retry must not duplicate user bubble');
      assert.strictEqual(await page.locator('.bubble.assistant').count(), 2, 'Retry must replace failed assistant bubble');

      // XSS assertions
      const xssTriggered = await page.evaluate(() => Boolean((window).__xss));
      assert.strictEqual(xssTriggered, false);
      assert.strictEqual(await page.locator('.messages script').count(), 0);
      assert.strictEqual(await page.locator('.messages a[href^="javascript:"]').count(), 0);
      assert.strictEqual(await page.locator('.messages a[href="https://example.org/museum"]').count(), 1);

      // Stop button mid-request
      await page.fill('#question', 'Another slow question');
      await page.click('.send-button');
      await page.waitForSelector('.stop-button');
      await page.click('.stop-button');
      await page.waitForSelector('.send-button');
      await page.waitForSelector('text=Stopped.');

      assert.strictEqual(errs.pageErrors.length, 0, `Unexpected pageErrors: ${errs.pageErrors}`);
      await ctx.close();
    }

    // 5. Upload guard (SVG / PDF rejected client-side) & click-only MediaStream cleanup on navigation
    {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
      const page = await ctx.newPage();
      await page.addInitScript(() => {
        window.__cameraCalls = 0;
        window.__stoppedTracks = 0;
        const orig = navigator.mediaDevices && navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
        if (orig) {
          Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
            configurable: true,
            value: async (constraints) => {
              window.__cameraCalls += 1;
              const stream = await orig(constraints);
              for (const t of stream.getTracks()) {
                const origStop = t.stop.bind(t);
                t.stop = () => {
                  window.__stoppedTracks += 1;
                  return origStop();
                };
              }
              return stream;
            },
          });
        }
      });
      await page.goto(`${BASE_URL}/`, { waitUntil: 'networkidle' });
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0, 'Camera must remain closed on page load');
      const input = page.locator('input[type="file"]');
      await input.setInputFiles({
        name: 'bad.svg',
        mimeType: 'image/svg+xml',
        buffer: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"></svg>'),
      });
      await page.waitForSelector('text=SVG and PDF are not supported');
      await input.setInputFiles({
        name: 'doc.pdf',
        mimeType: 'application/pdf',
        buffer: Buffer.from('%PDF-1.4'),
      });
      await page.waitForSelector('text=SVG and PDF are not supported');
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0, 'Rejected uploads must not open the camera');
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.waitForSelector('text=Point your camera at an artifact');
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 1, 'Camera should open after the explicit button click');

      // Upload valid raster image (mock decode-qr -> triggers client-side navigate('/artifact/CMA-101358')) -> ScanPage unmounts & stops track
      await page.route('**/api/decode-qr', (route) =>
        route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ payload: 'CMA-101358' }) })
      );
      await page.route('**/api/match', (route) =>
        route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ artifact_id: 'CMA-101358' }) })
      );
      const validPng = Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
        'base64'
      );
      await input.setInputFiles({ name: 'qr.png', mimeType: 'image/png', buffer: validPng });
      await page.waitForSelector('h1:has-text("Shah Jahan")');
      const stopped = await page.evaluate(() => window.__stoppedTracks);
      assert.ok(stopped >= 1, `Expected camera track.stop() on unmount, got ${stopped}`);
      await ctx.close();
    }

    // 6. Axe-core + overflow + final screenshots across all 5 viewports (Scan + Artifact, light + dark)
    const viewports = [
      { name: '360x640', width: 360, height: 640 },
      { name: '390x844', width: 390, height: 844 },
      { name: '768x1024', width: 768, height: 1024 },
      { name: '1366x768', width: 1366, height: 768 },
      { name: '1920x1080', width: 1920, height: 1080 },
    ];

    for (const vp of viewports) {
      const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
      const page = await ctx.newPage();
      const errs = attachErrorCollector(page);

      // Scan page (light)
      await page.goto(`${BASE_URL}/`, { waitUntil: 'networkidle' });
      await page.waitForSelector('h2:has-text("Scan an artifact")');
      await waitForPageSettled(page);
      const scanOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
      assert.strictEqual(scanOverflow, false, `Horizontal overflow on Scan at ${vp.name}`);
      axeSummary.push(await runAxe(page, `scan-light-${vp.name}`));
      await page.screenshot({ path: path.join(OUT_DIR, `scan-light-${vp.name}.png`), fullPage: false });

      // Artifact page (light) with chat answer + scores
      await page.route('**/api/chat', async (route) => {
        const body =
          'event: token\ndata: "This portrait depicts Emperor Shah Jahan."\n\n' +
          'event: done\ndata: {"pipeline":{"path":"corrective_rag_local","vector_db":{"queried":true,"chunk_ids":["c1"],"pages":[1]},"llm":{"used":true,"model":"museum-guide:1.5b","prompt_tokens":10,"output_tokens":8},"web":{"used":false,"urls":[]},"integrity":{"passed":true,"checks":[{"name":"grounded","ok":true}]}},"groundedness":{"ok":true}}\n\n' +
          'event: scores\ndata: {"status":"ready","method":"lexical_entity_v1","calibrated":false,"faithfulness":94,"estimated_accuracy":91,"refusal":{"refused":false,"reason_code":null},"unsupported_claims":[],"sentence_support":[{"sentence":"This portrait depicts Emperor Shah Jahan.","supported":true,"lexical_overlap":0.95,"missing_entities":[]}],"sources":{"museum":[1],"web":[],"structured":true}}\n\n';
        await route.fulfill({ status: 200, headers: { 'Content-Type': 'text/event-stream' }, body });
      });
      await page.goto(`${BASE_URL}/artifact/CMA-101358`, { waitUntil: 'networkidle' });
      await page.waitForSelector('h1:has-text("Shah Jahan")');
      await page.fill('#question', 'Who is depicted?');
      await page.click('.send-button');
      await page.waitForSelector('text=Faithfulness (automatic check)');
      await waitForPageSettled(page);

      const artOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
      assert.strictEqual(artOverflow, false, `Horizontal overflow on Artifact at ${vp.name}`);
      axeSummary.push(await runAxe(page, `artifact-light-${vp.name}`));
      await page.screenshot({ path: path.join(OUT_DIR, `artifact-light-${vp.name}.png`), fullPage: false });

      if (vp.name === '390x844' || vp.name === '1366x768') {
        await page.click('.theme');
        await waitForPageSettled(page);
        axeSummary.push(await runAxe(page, `artifact-dark-${vp.name}`));
        await page.screenshot({ path: path.join(OUT_DIR, `artifact-dark-${vp.name}.png`), fullPage: false });
      }

      assert.strictEqual(errs.consoleErrors.length, 0, `Console errors on ${vp.name}: ${errs.consoleErrors}`);
      assert.strictEqual(errs.pageErrors.length, 0, `Page errors on ${vp.name}: ${errs.pageErrors}`);
      assert.strictEqual(errs.failedRequests.length, 0, `Failed requests on ${vp.name}: ${errs.failedRequests}`);
      await ctx.close();
    }

    console.log('PHASE4 E2E PASSED');
    console.log(JSON.stringify(axeSummary));
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
