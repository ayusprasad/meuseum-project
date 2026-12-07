const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

async function main() {
  const browser = await chromium.launch({ headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const dist = path.resolve(__dirname, '../frontend/dist');
    const base = process.env.BASE_URL || 'http://museum.test/';
    if (base.startsWith('http://museum.test/')) await page.route('http://museum.test/**', async route => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname.startsWith('/api/')) return route.fallback();
      const relative = pathname.startsWith('/assets/') ? pathname.slice(1) : 'index.html';
      const target = path.resolve(dist, relative);
      if (!target.startsWith(dist) || !fs.existsSync(target)) return route.fulfill({ status: 404, body: 'Missing asset' });
      const type = target.endsWith('.js') ? 'text/javascript' : target.endsWith('.css') ? 'text/css' : 'text/html';
      return route.fulfill({ status: 200, contentType: type, body: fs.readFileSync(target) });
    });
    let posted = false;
    await page.route('**/api/upload', async route => {
      const body = route.request().postDataBuffer();
      assert(body.includes(Buffer.from('sample.pdf')));
      posted = true;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ results: [
        { filename: 'sample.pdf', status: 'added', artifact_id: 'UPL-000001', reason: null, pdf_url: '/media/uploads/UPL-000001_sample.pdf' },
        { filename: 'copy.pdf', status: 'duplicate', artifact_id: null, reason: 'Exact PDF already exists' },
      ] }) });
    });
    await page.goto(base);
    await page.getByRole('link', { name: 'Add document' }).click();
    await page.getByRole('heading', { name: 'Add a document' }).waitFor();
    await page.locator('#document-files').setInputFiles([
      { name: 'sample.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.7\nexample') },
      { name: 'copy.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.7\nexample') },
    ]);
    await page.getByRole('button', { name: 'Add documents' }).click();
    await page.getByRole('region', { name: 'Upload results' }).waitFor();
    assert(posted);
    assert.equal(await page.getByText('duplicate', { exact: true }).count(), 1);
    assert.equal(await page.getByRole('link', { name: 'Open artifact' }).count(), 1);
    assert.equal(await page.getByRole('link', { name: 'Download QR-stamped PDF' }).count(), 1);
    assert.equal(await page.getByRole('link', { name: 'Ask the guide' }).count(), 1);
    await page.goto(base);
    await page.getByRole('link', { name: 'Add document' }).click();
    await page.locator('.document-drop').evaluate(element => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(['%PDF-1.7\nexample'], 'dragged.pdf', { type: 'application/pdf' }));
      element.dispatchEvent(new DragEvent('drop', { bubbles: true, dataTransfer: transfer }));
    });
    await page.getByText('1 selected: dragged.pdf').waitFor();
    console.log('PASS Add document UI: multi-file upload, results, actions, drag/drop (mobile viewport)');
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
