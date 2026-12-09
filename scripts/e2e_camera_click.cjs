const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '..');
const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:5173';
const PYTHON = process.env.PYTHON || path.join(ROOT, '.venv', 'Scripts', 'python.exe');
const CAMERA_Y4M = path.join(os.tmpdir(), 'museum-guide-fake-camera.y4m');
const IDLE_CAMERA_Y4M = path.join(os.tmpdir(), 'museum-guide-idle-camera.y4m');
const QR = path.join(ROOT, 'data', 'qrs', 'CMA-101358.png');
const SCREENSHOTS = path.join(ROOT, 'docs', 'screenshots');
fs.mkdirSync(SCREENSHOTS, { recursive: true });
const CHROME = process.env.PW_EXE || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

function createIdleCameraFixture() {
  const width = 320;
  const height = 240;
  const header = Buffer.from(`YUV4MPEG2 W${width} H${height} F10:1 Ip A1:1 C420jpeg\nFRAME\n`, 'ascii');
  const y = Buffer.alloc(width * height, 82);
  const u = Buffer.alloc(width * height / 4, 112);
  const v = Buffer.alloc(width * height / 4, 104);
  fs.writeFileSync(IDLE_CAMERA_Y4M, Buffer.concat([header, y, u, v]));
}

const spy = ({ errorName = '', delayMs = 0, overconstrainedOnce = false } = {}) => ({
  errorName, delayMs, overconstrainedOnce,
});

async function installSpy(page, options = spy()) {
  await page.addInitScript((config) => {
    window.__cameraCalls = 0;
    window.__cameraTracks = [];
    window.__cameraConstraints = [];
    window.__fakeHidden = false;
    const media = navigator.mediaDevices;
    const original = media?.getUserMedia?.bind(media);
    if (!original) return;
    Object.defineProperty(media, 'getUserMedia', {
      configurable: true,
      value: async (constraints) => {
        window.__cameraCalls += 1;
        const call = window.__cameraCalls;
        window.__cameraConstraints.push(constraints);
        if (config.delayMs) await new Promise((resolve) => setTimeout(resolve, config.delayMs));
        if (config.overconstrainedOnce && call === 1) throw new DOMException('Constraint unavailable', 'OverconstrainedError');
        if (config.errorName) throw new DOMException('Mock camera failure', config.errorName);
        const stream = await original(constraints);
        window.__cameraTracks.push(...stream.getTracks());
        return stream;
      },
    });
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => Boolean(window.__fakeHidden) });
  }, options);
}

async function openScan(browser, options = {}) {
  const context = await browser.newContext({
    viewport: options.viewport || { width: 1280, height: 800 },
    permissions: options.permissions || ['camera'],
  });
  if (options.mapHostToLocalhost) {
    const portPart = new URL(BASE_URL).port ? `:${new URL(BASE_URL).port}` : '';
    await context.route(`http://museum-guide.insecure.test${portPart}/**`, (route) => {
      const requestUrl = new URL(route.request().url());
      void route.continue({ url: `${BASE_URL}${requestUrl.pathname}${requestUrl.search}` });
    });
  }
  const page = await context.newPage();
  await installSpy(page, options.spy || spy());
  await page.goto(options.baseUrl || BASE_URL, { waitUntil: 'networkidle' });
  await page.getByRole('heading', { name: 'Scan an artifact' }).waitFor();
  return { context, page };
}

async function start(page, label = 'Scan QR code') {
  await page.getByRole('button', { name: label }).click();
  await page.getByText('Point your camera at an artifact’s QR code.', { exact: true }).waitFor({ timeout: 10000 });
}

async function tracksEnded(page) {
  return page.evaluate(() => window.__cameraTracks.length > 0 && window.__cameraTracks.every((track) => track.readyState === 'ended'));
}

async function dispatchImage(page, kind) {
  const data = fs.readFileSync(QR).toString('base64');
  await page.evaluate(({ kind, data }) => {
    const bytes = Uint8Array.from(atob(data), (x) => x.charCodeAt(0));
    const file = new File([bytes], 'qr.png', { type: 'image/png' });
    const transfer = new DataTransfer();
    transfer.items.add(file);
    if (kind === 'paste') {
      window.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, clipboardData: transfer }));
    } else {
      document.querySelector('.scan-card').dispatchEvent(new DragEvent('drop', { bubbles: true, dataTransfer: transfer }));
    }
  }, { kind, data });
}

async function run() {
  createIdleCameraFixture();
  execFileSync(PYTHON, [path.join(ROOT, 'scripts', 'make_fake_camera.py'), QR, CAMERA_Y4M], { cwd: ROOT });
  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: true,
    args: ['--no-sandbox', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-video-capture=${IDLE_CAMERA_Y4M}`],
  });
  let passed = 0;
  async function test(name, fn) {
    try { await fn(); console.log(`PASS ${name}`); passed += 1; }
    catch (error) { console.error(`FAIL ${name}: ${error.message}`); process.exitCode = 1; }
  }

  try {
    for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['mobile', { width: 390, height: 844 }]]) {
      const { context, page } = await openScan(browser, { viewport });
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0);
      await page.screenshot({ path: path.join(SCREENSHOTS, `camera-idle-${label}.png`), fullPage: true });
      await start(page);
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 1);
      await page.getByRole('button', { name: 'Stop scanning' }).waitFor();
      await page.screenshot({ path: path.join(SCREENSHOTS, `camera-scanning-${label}.png`), fullPage: true });
      await page.getByRole('button', { name: 'Stop scanning' }).click();
      await page.waitForFunction(() => window.__cameraTracks.length > 0 && window.__cameraTracks.every((t) => t.readyState === 'ended'));
      await context.close();
    }
    console.log('PASS desktop/mobile idle and scanning screenshots'); passed += 1;

    for (const [label, viewport] of [['desktop', { width: 1280, height: 800 }], ['mobile', { width: 390, height: 844 }]]) {
      const { context, page } = await openScan(browser, { viewport, spy: spy({ errorName: 'NotAllowedError' }) });
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.getByRole('alert').getByText('Camera permission was denied', { exact: false }).waitFor();
      await page.getByRole('button', { name: 'Try again' }).waitFor();
      await page.screenshot({ path: path.join(SCREENSHOTS, `camera-error-${label}.png`), fullPage: true });
      await context.close();
    }
    console.log('PASS desktop/mobile permission error screenshots'); passed += 1;

    for (const kind of ['upload', 'paste', 'drop']) {
      const { context, page } = await openScan(browser);
      if (kind === 'upload') await page.locator('input[type=file]').setInputFiles(QR);
      else await dispatchImage(page, kind);
      await page.waitForURL('**/artifact/CMA-101358');
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0, `${kind} must not request camera access`);
      console.log(`PASS ${kind} leaves camera closed`); passed += 1;
      await context.close();
    }

    const qrBrowser = await chromium.launch({
      executablePath: CHROME,
      headless: true,
      args: ['--no-sandbox', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-video-capture=${CAMERA_Y4M}`],
    });
    try {
      const { context, page } = await openScan(qrBrowser);
      let tracksEndedBeforeMatch = false;
      await page.route('**/api/match', async (route) => {
        tracksEndedBeforeMatch = await tracksEnded(page);
        await route.continue();
      });
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0);
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.waitForURL('**/artifact/CMA-101358', { timeout: 20000 });
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 1);
      assert.strictEqual(tracksEndedBeforeMatch, true, 'tracks must end before the match request and navigation');
      assert.strictEqual(await tracksEnded(page), true);
      console.log('PASS successful QR decode ends every track before match/navigation'); passed += 1;
      await context.close();
    } finally { await qrBrowser.close(); }

    {
      const { context, page } = await openScan(browser);
      await start(page);
      await page.getByRole('button', { name: 'Stop scanning' }).click();
      assert.strictEqual(await tracksEnded(page), true);
      console.log('PASS Stop ends every media track'); passed += 1;
      await context.close();
    }
    {
      const { context, page } = await openScan(browser);
      await start(page);
      await page.evaluate(() => { window.__fakeHidden = true; document.dispatchEvent(new Event('visibilitychange')); });
      await page.waitForFunction(() => window.__cameraTracks.length > 0 && window.__cameraTracks.every((t) => t.readyState === 'ended'));
      await page.getByText('Camera paused while this tab was hidden', { exact: false }).waitFor();
      await page.evaluate(() => { window.__fakeHidden = false; document.dispatchEvent(new Event('visibilitychange')); });
      await page.waitForTimeout(300);
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 1, 'visible tab must not auto-restart');
      await start(page, 'Tap to resume scanning');
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 2);
      await page.getByRole('button', { name: 'Stop scanning' }).click();
      console.log('PASS hidden tab stops tracks and requires a click to resume'); passed += 1;
      await context.close();
    }
    {
      const { context, page } = await openScan(browser);
      await start(page);
      await page.evaluate(() => { history.pushState({}, '', '/artifact/CMA-101358'); dispatchEvent(new PopStateEvent('popstate')); });
      await page.getByRole('heading', { name: 'Shah Jahan' }).waitFor();
      assert.strictEqual(await tracksEnded(page), true, 'route unmount must end every media track');
      console.log('PASS route change unmount ends every media track'); passed += 1;
      await context.close();
    }
    {
      const { context, page } = await openScan(browser);
      await start(page);
      await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')));
      assert.strictEqual(await tracksEnded(page), true);
      console.log('PASS pagehide ends every media track'); passed += 1;
      await context.close();
    }
    {
      const { context, page } = await openScan(browser, { spy: spy({ errorName: 'NotAllowedError' }) });
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0);
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.getByRole('alert').getByText('Camera permission was denied', { exact: false }).waitFor();
      await page.locator('input[type=file]').setInputFiles(QR);
      await page.waitForURL('**/artifact/CMA-101358');
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 1);
      console.log('PASS permission error has retry and upload still works'); passed += 1;
      await context.close();
    }
    for (const [name, message] of [
      ['NotFoundError', 'No camera was found'],
      ['NotReadableError', 'camera is in use by another app or tab'],
      ['AbortError', 'couldn’t start the camera'],
    ]) {
      const { context, page } = await openScan(browser, { spy: spy({ errorName: name }) });
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.getByRole('alert').getByText(message, { exact: false }).waitFor();
      await page.getByRole('button', { name: 'Try again' }).waitFor();
      console.log(`PASS ${name} maps to its accurate retryable error`); passed += 1;
      await context.close();
    }
    {
      const { context, page } = await openScan(browser, { spy: spy({ overconstrainedOnce: true }) });
      await start(page);
      const constraints = await page.evaluate(() => window.__cameraConstraints);
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 2);
      assert.strictEqual(constraints[0].video.facingMode.ideal, 'environment');
      assert.strictEqual(constraints[1].video, true);
      await page.getByRole('button', { name: 'Stop scanning' }).click();
      console.log('PASS OverconstrainedError retries with relaxed camera constraints'); passed += 1;
      await context.close();
    }
    {
      const { context, page } = await openScan(browser, { spy: spy({ delayMs: 400 }) });
      const button = page.getByRole('button', { name: 'Scan QR code' });
      await button.click();
      await page.evaluate(() => document.querySelector('.camera-action').dispatchEvent(new MouseEvent('click', { bubbles: true })));
      await page.getByText('Point your camera at an artifact’s QR code.', { exact: true }).waitFor();
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 1);
      await page.getByRole('button', { name: 'Stop scanning' }).click();
      console.log('PASS rapid repeated start requests open one stream'); passed += 1;
      await context.close();
    }
    {
      const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, permissions: ['camera'] });
      const page = await context.newPage();
      await installSpy(page);
      const nav = await page.goto(BASE_URL, { waitUntil: 'networkidle' });
      const permHeader = nav.headers()['permissions-policy'] || '';
      assert.ok(permHeader.includes('camera=(self)'), 'Expected Permissions-Policy camera=(self), got: ' + permHeader);

      // Paste QR text input should work with old host/port and bare ID with whitespace
      await page.locator('#qr-text-input').fill('  http://10.240.23.179:8765/e/CMA-101358/  ');
      await page.getByRole('button', { name: 'Open', exact: true }).click();
      await page.waitForURL('**/artifact/CMA-101358');
      await page.goto(BASE_URL, { waitUntil: 'networkidle' });
      await page.locator('#qr-text-input').fill('  cma-101358 \n');
      await page.getByRole('button', { name: 'Open', exact: true }).click();
      await page.waitForURL('**/artifact/CMA-101358');
      console.log('PASS Permissions-Policy camera=(self) header and paste-text QR fallback'); passed += 1;
      await context.close();
    }
    {
      const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, permissions: ['camera'] });
      const page = await context.newPage();
      await installSpy(page);
      await page.route(/jsqr/i, (route) => route.abort());
      await page.goto(BASE_URL, { waitUntil: 'networkidle' });
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.getByRole('alert').getByText('Could not load the QR scanner module', { exact: false }).waitFor({ timeout: 10000 });
      await page.getByRole('button', { name: 'Try again' }).waitFor();
      await page.getByRole('button', { name: 'Upload photo of QR' }).waitFor();
      await page.getByRole('button', { name: 'Paste QR text' }).waitFor();
      assert.strictEqual(await tracksEnded(page), true, 'tracks must stop when jsQR fails to load');
      console.log('PASS jsQR chunk failure stops tracks and shows one-click alternatives'); passed += 1;
      await context.close();
    }
    {
      const portPart = new URL(BASE_URL).port ? `:${new URL(BASE_URL).port}` : '';
      const insecureBaseUrl = `http://museum-guide.insecure.test${portPart}`;
      const { context, page } = await openScan(browser, { baseUrl: insecureBaseUrl, permissions: [], mapHostToLocalhost: true });
      assert.strictEqual(await page.evaluate(() => window.isSecureContext), false, 'insecure-context check needs a real non-secure origin');
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0);
      await page.getByRole('button', { name: 'Scan QR code' }).click();
      await page.getByRole('alert').getByText('requires localhost or HTTPS', { exact: false }).waitFor();
      assert.strictEqual(await page.evaluate(() => window.__cameraCalls), 0);
      console.log('PASS insecure context explains localhost/HTTPS without calling getUserMedia'); passed += 1;
      await context.close();
    }
  } finally {
    await browser.close();
    if (fs.existsSync(IDLE_CAMERA_Y4M)) fs.unlinkSync(IDLE_CAMERA_Y4M);
    if (fs.existsSync(CAMERA_Y4M)) fs.unlinkSync(CAMERA_Y4M);
  }
  console.log(`Completed ${passed} camera checks`);
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
