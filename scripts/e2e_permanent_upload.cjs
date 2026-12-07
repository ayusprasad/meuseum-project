const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

async function main() {
  const base = process.env.BASE_URL || 'http://127.0.0.1:5174';
  const fixture = process.env.UPLOAD_PDF_FIXTURE || path.resolve(__dirname, '../logs/permanent-ui-fixture.pdf');
  const browser = await chromium.launch({ headless: true, executablePath: process.env.PW_EXE || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const first = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const internal = path.resolve(__dirname, '../data/museum.db').replace(/\\/g, '/');
    assert.equal((await first.request.get(base + '/@fs/' + internal)).status(), 403);
    const a = await first.newPage();
    await a.goto(base + '/add-document');
    await a.locator('#document-files').setInputFiles(fixture);
    await a.getByLabel('Ask about this PDF (optional)').fill('What geometric symbol is stitched into this textile?');
    await a.getByRole('button', { name: 'Upload and ask' }).click();
    await a.waitForURL(/\/artifact\/UPL-\d+$/, { timeout: 120000 });
    const ident = new URL(a.url()).pathname.split('/').pop();
    const bubble = a.locator('.bubble.assistant').last();
    await bubble.getByRole('region', { name: 'Answer evaluation' }).waitFor();
    assert.match(await bubble.textContent(), /green triangle/i);
    await a.getByText(/Community-added/).waitFor();
    const shots = path.resolve(__dirname, '../docs/screenshots');
    fs.mkdirSync(shots, { recursive: true });
    await a.screenshot({ path: path.join(shots, 'permanent-artifact-desktop.png'), fullPage: true });
    const second = await browser.newContext({ viewport: { width: 390, height: 844 } });
    assert.equal((await second.cookies()).length, 0);
    const qr = await second.request.get(base + '/media/qrs/' + ident + '.png');
    const decoded = await second.request.post(base + '/api/decode-qr', { multipart: { file: { name: 'qr.png', mimeType: 'image/png', buffer: await qr.body() } } });
    const payload = (await decoded.json()).payload;
    const matched = await second.request.post(base + '/api/match', { data: { payload } });
    assert.equal((await matched.json()).artifact_id, ident);
    const b = await second.newPage();
    await b.goto(payload);
    await b.getByText(/Community-added/).waitFor();
    await b.getByLabel('Your question', { exact: true }).fill('What material is this textile made from?');
    await b.getByRole('button', { name: 'Send question' }).click();
    const answer = b.locator('.bubble.assistant').last();
    await answer.getByRole('region', { name: 'Answer evaluation' }).waitFor({ timeout: 90000 });
    assert.match(await answer.textContent(), /linen/i);
    await b.screenshot({ path: path.join(shots, 'permanent-artifact-mobile.png'), fullPage: true });
    const pdf = await second.request.get(base + (await (await second.request.get(base + '/api/artifacts/' + ident)).json()).pdf_url);
    assert.equal(pdf.status(), 200);
    await b.goto(base + '/collection');
    await b.getByLabel('Find an object by name or artifact ID').fill(ident);
    await b.getByRole('link', { name: /Museum Textile Study/ }).waitFor();
    await a.goto(base + '/add-document');
    await a.locator('#document-files').setInputFiles(fixture);
    await a.getByRole('button', { name: 'Add documents' }).click();
    await a.waitForURL('**/artifact/' + ident, { timeout: 60000 });
    console.log(`PASS upload + SSE answer, clean visitor QR scan/chat, duplicate redirect, source PDF: ${ident}`);
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
