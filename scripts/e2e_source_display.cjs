const { chromium } = require('playwright');
const assert = require('node:assert/strict');

async function main() {
  const browser = await chromium.launch({ headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' });
  try {
    const page = await browser.newPage();
    await page.route('**/api/chat', async (route) => {
      const question = route.request().postDataJSON().question;
      const web = question === 'web';
      const url = 'https://en.wikipedia.org/wiki/Bronze';
      const event = (name, value) => `event: ${name}\ndata: ${JSON.stringify(value)}\n\n`;
      const pipeline = {
        path: web ? 'corrective_rag_web' : 'corrective_rag_local',
        vector_db: { queried: true, chunk_ids: [], pages: [1, 2] },
        llm: { used: true, model: 'fixture', prompt_tokens: 1, output_tokens: 1 },
        web: { used: web, urls: web ? [url] : [] },
        integrity: { passed: true, checks: [] },
      };
      const score = {
        status: 'ready', method: 'lexical_entity_v1', calibrated: false,
        faithfulness: 100, estimated_accuracy: 90,
        refusal: { refused: false, reason_code: null }, unsupported_claims: [],
        sentence_support: [{ sentence: 'A supported answer.', supported: true, lexical_overlap: 1, missing_entities: [] }],
        sources: { museum: [1, 2], web: web ? [url] : [], structured: false },
      };
      const body = event('status', { branch: web ? 'searching_web' : 'CORRECT', pages: [1, 2] })
        + event('token', web ? 'A web answer [W1]' : 'A museum answer [p.1]')
        + event('sources', web ? [] : [1, 2])
        + event('done', { pipeline, groundedness: { ok: true } })
        + event('scores', score);
      await route.fulfill({ status: 200, contentType: 'text/event-stream', body });
    });
    await page.route('**/api/artifacts/*/warm', r => r.fulfill({ status: 202, body: '{}' }));
    await page.goto('http://127.0.0.1:5173/artifact/CMA-101358');
    for (const question of ['web', 'local']) {
      await page.getByLabel('Your question', { exact: true }).fill(question);
      await page.getByRole('button', { name: 'Send question' }).click();
      const answer = page.locator('.bubble.assistant').last();
      await answer.getByRole('region', { name: 'Answer evaluation' }).waitFor();
      if (question === 'web') {
        assert.equal(await answer.getByText(/Museum records p\./).count(), 0);
        assert.equal(await answer.getByText(/Found it on p\./).count(), 0);
        const link = answer.getByRole('link', { name: 'en.wikipedia.org ↗' });
        assert.equal(await link.getAttribute('href'), 'https://en.wikipedia.org/wiki/Bronze');
        assert(await link.isVisible());
        assert.equal(await answer.locator('details').getByRole('link').count(), 0);
      } else {
        assert.equal(await answer.getByText('Museum records p.1').count(), 1);
        assert.equal(await answer.getByText('Museum records p.2').count(), 1);
        assert.equal(await answer.getByLabel('Websites used for this answer').count(), 0);
      }
    }
    console.log('PASS web and local source display');
  } finally {
    await browser.close();
  }
}

main().catch(e => { console.error(e); process.exitCode = 1; });
