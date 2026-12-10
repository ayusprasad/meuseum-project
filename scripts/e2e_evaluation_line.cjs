// Answer-specific evaluation display, with deterministic SSE fixtures.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
async function main(){
 const browser=await chromium.launch({headless:true,executablePath:'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'});
 try{
  for(const [name,viewport] of [['desktop',{width:1440,height:1000}],['mobile',{width:390,height:844}]]){
   const ctx=await browser.newContext({viewport});const page=await ctx.newPage();
   await page.route('**/api/chat',async route=>{
    const q=route.request().postDataJSON().question;
    const evt=(k,v)=>`event: ${k}\ndata: ${JSON.stringify(v)}\n\n`;
    const refused=q==='refusal';const low=q==='unsupported';
    const pipeline={path:refused?'refusal_no_llm':q==='web'?'corrective_rag_web':q==='cache'?'cache_hit':q==='structured'?'structured_fast_path':'corrective_rag_local',
     vector_db:{queried:true,chunk_ids:[],pages:[2]},llm:{used:true,model:'fixture',prompt_tokens:1,output_tokens:1},
     web:{used:q==='web',urls:q==='web'?['https://en.wikipedia.org/wiki/Bronze']:[]},integrity:{passed:q==='failed_integrity'?false:true,checks:[]}};
    const score=q==='unavailable'?{status:'unavailable'}:{status:'ready',method:'lexical_entity_v1',calibrated:true,
     faithfulness:refused?null:low?50:100,estimated_accuracy:refused?null:low?45:98,
     refusal:{refused,reason_code:refused?'off_topic':null},hallucination_check:low?'Review needed':'Passed',unsupported_claims:low?['Unsupported example']:[],
     sentence_support:refused?[]:[{sentence:'Supported example',supported:true,lexical_overlap:1,missing_entities:[]},...(low?[{sentence:'Unsupported example',supported:false,lexical_overlap:0,missing_entities:[]}]:[])],
     sources:{museum:[2],web:q==='web'?pipeline.web.urls:[],structured:q==='structured'}};
    let body=evt('status',{pages:[2]})+evt('token',`Answer for ${q}.`);
    if(q==='error')body+=evt('error',{message:'Provider unavailable'});
    else{body+=evt('done',{pipeline,groundedness:{ok:true}});if(q!=='missing')body+=evt('scores',score)}
    await route.fulfill({status:200,contentType:'text/event-stream',body});
   });
   await page.route('**/api/artifacts/*/warm',r=>r.fulfill({status:202,body:'{}'}));
   await page.goto('http://127.0.0.1:5173/artifact/CMA-101358');
   const cases=['structured','local','web','cache','unsupported','failed_integrity','refusal','unavailable','missing','error'];
   for(const q of cases){
    await page.getByLabel('Your question',{exact:true}).fill(q);await page.getByRole('button',{name:'Send question'}).click();
    const answer=page.locator('.bubble.assistant').last();
    if(q==='error'){await answer.getByText('Answer incomplete').waitFor();continue}
    const row=answer.getByRole('region',{name:'Answer evaluation'});await row.waitFor();
    await row.getByText('How was this checked?',{exact:true}).click();
    const value=await row.innerText();
    for(const label of ['Faithfulness','Est. accuracy','Supported','Unsupported','Integrity','Hallucination check'])assert(value.includes(label),label);
    if(['unavailable','missing','refusal'].includes(q)){assert(value.includes('N/A'));assert(!value.includes('100%'));}
    else if(q==='unsupported'){assert(value.includes('50%'));assert(value.includes('1/2'));assert(value.includes('Review needed'));assert(value.includes('Partly supported'));}
    else if(q==='failed_integrity'){assert(value.includes('Failed'));assert(value.includes('Partly supported'));}
    else{assert(value.includes('100%'));assert(value.includes('98%'));assert(value.includes('1/1'));assert(value.includes('Passed'));}
    const rowLayout=await row.evaluate(e=>({scrollWidth:e.scrollWidth,clientWidth:e.clientWidth,whiteSpace:getComputedStyle(e).whiteSpace}));
    assert(rowLayout.scrollWidth<=rowLayout.clientWidth,'metrics must wrap without horizontal scrolling');
    assert.equal(rowLayout.whiteSpace,'normal','metrics text must be allowed to wrap');
    assert(await page.locator('body').evaluate(e=>e.scrollWidth<=window.innerWidth),'no page overflow');
    if(q==='unsupported')await page.locator('.conversation').screenshot({path:path.join(__dirname,'..','docs','screenshots','ui-v2',`evaluation-${name}.png`)});
   }
   const first=page.locator('.bubble.assistant').filter({hasText:'Answer for structured.'});
   assert((await first.getByRole('region',{name:'Answer evaluation'}).innerText()).includes('98%'),'older answer retains its own evaluation');
    console.log(`PASS ${name}: ${cases.length} evaluation cases, wrapped evidence and answer isolation`);await ctx.close();
  }
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});
