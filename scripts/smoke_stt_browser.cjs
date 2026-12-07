// Exercise real MediaRecorder/Opus -> live /api/stt with a synthetic microphone.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
async function main(){
 const audio=path.resolve(process.argv[2]);
 const browser=await chromium.launch({headless:true,executablePath:'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',args:[
  '--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream',`--use-file-for-fake-audio-capture=${audio}%noloop`
 ]});
 try{
  const context=await browser.newContext({permissions:['microphone']});
  const page=await context.newPage();
  await page.addInitScript(()=>{localStorage.setItem('museum-auto-voice','false');localStorage.setItem('museum-read-voice','false')});
  await page.goto('http://127.0.0.1:5173/artifact/CMA-101358');
  const mic=page.getByLabel('Speak your question');
  await mic.click();await page.getByText(/Listening locally/).waitFor();
  await page.waitForTimeout(4000);
  const responsePromise=page.waitForResponse(r=>r.url().endsWith('/api/stt'),{timeout:60000});
  await mic.click();const response=await responsePromise;const result=await response.json();
  assert.equal(response.status(),200);assert.equal(result.model,'small.en');
  await page.waitForFunction(()=>document.querySelector('#question').value.trim().length>0);
  const question=await page.getByLabel('Your question',{exact:true}).inputValue();
  assert.equal(question.toLowerCase().replace(/[^a-z ]/g,'').trim(),'what materials were used');
  assert.equal(await mic.getAttribute('aria-pressed'),'false');
  console.log('PASS real browser audio capture -> Opus -> local small.en -> editable question:',question);
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});
