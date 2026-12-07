const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

function pdf(title) {
  const lines = [
    `${title} is a museum artifact in a local collection.`,
    'This object is a brass navigation instrument with a nine-point copper star.',
    'The catalogue says that the nine-point copper star marks the direction of travel.',
    'A museum curator recorded the shape, material, and symbol on the instrument.',
    'Visitors can study the object and ask questions about its documented features.',
  ];
  const stream = `BT /F1 12 Tf 50 780 Td 17 TL\n${lines.map(line => `(${line}) Tj T*`).join('\n')}\nET`;
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
    `<< /Length ${Buffer.byteLength(stream)} >>\nstream\n${stream}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    `<< /Title (${title}) >>`,
  ];
  let content = '%PDF-1.4\n';
  const offsets = [0];
  objects.forEach((object, index) => { offsets.push(Buffer.byteLength(content)); content += `${index + 1} 0 obj\n${object}\nendobj\n`; });
  const xref = Buffer.byteLength(content);
  content += `xref\n0 7\n0000000000 65535 f \n${offsets.slice(1).map(n => `${String(n).padStart(10, '0')} 00000 n \n`).join('')}`;
  content += `trailer\n<< /Size 7 /Root 1 0 R /Info 6 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(content, 'ascii');
}

async function main() {
  const browser = await chromium.launch({ headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await page.goto(process.env.V2_URL || 'http://127.0.0.1:5174/');
    await page.getByRole('link', { name: 'Add document' }).click();
    const title = `V2 Live Brass Sextant ${Date.now()}`;
    await page.locator('#document-files').setInputFiles({ name: 'live-brass-sextant.pdf', mimeType: 'application/pdf', buffer: pdf(title) });
    await page.getByRole('button', { name: 'Add documents' }).click();
    const results = page.getByRole('region', { name: 'Upload results' });
    await results.waitFor({ timeout: 90000 });
    assert.equal(await results.getByText('added', { exact: true }).count(), 1, await results.textContent());
    const open = results.getByRole('link', { name: 'Open artifact' });
    const href = await open.getAttribute('href');
    assert(href && href.startsWith('/artifact/UPL-'));
    assert.equal(await results.getByRole('link', { name: 'Download QR-stamped PDF' }).count(), 1);
    const screenshot = path.resolve(__dirname, '../docs/screenshots/v2-upload-mobile.png');
    fs.mkdirSync(path.dirname(screenshot), { recursive: true });
    await page.screenshot({ path: screenshot, fullPage: true });
    await open.click();
    await page.getByText(title, { exact: true }).first().waitFor({ timeout: 15000 });
    console.log(`PASS live upload UI and artifact card: ${href}`);
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
