/* Mocked SSE UI checks; no generation or external service is called. */
const {chromium}=require('playwright');
const path=require('path'),fs=require('fs'),assert=require('assert');
const root=path.resolve(__dirname,'..'),dir=path.join(root,'docs','screenshots');fs.mkdirSync(dir,{recursive:true});
const chrome='C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
async function main(){
 const browser=await chromium.launch({headless:true,executablePath:chrome});
 try{
  for(const [name,viewport] of [['score-desktop',{width:1440,height:900}],['score-mobile',{width:390,height:844}]]){
   const c=await browser.newContext({viewport});
   await c.addInitScript(()=>{
    const real=window.fetch.bind(window);const enc=new TextEncoder();
    const evt=(type,value)=>`event: ${type}\ndata: ${JSON.stringify(value)}\n\n`;
    window.fetch=async(input,opts)=>{
     const url=typeof input==='string'?input:input.url;
     if(url.includes('/warm'))return new Response('{}',{status:202,headers:{'Content-Type':'application/json'}});
     if(!url.endsWith('/api/chat'))return real(input,opts);
     const q=JSON.parse(opts.body).question, structured=q.includes('materials'),refusal=q.includes('weather');
     const text=refusal?'I do not know; this is outside the guide.':structured?'The museum record lists gold and paper.':'The museum record describes a portrait.';
     const p={path:refusal?'refusal_no_llm':structured?'structured_fast_path':'corrective_rag_local',source:structured?'structured record':'museum record',vector_db:{queried:!structured,chunk_ids:[],pages:[2]},llm:{used:!structured&&!refusal,model:null,prompt_tokens:null,output_tokens:null},web:{used:false,urls:[]},integrity:{passed:true,checks:[{name:'no_generation_required',ok:true}]}};
     const scores={status:'ready',method:'lexical_entity_v1',calibrated:false,faithfulness:94,estimated_accuracy:refusal?null:89,refusal:{refused:refusal,reason_code:refusal?'off_topic':null},unsupported_claims:[],sentence_support:refusal?[]:[{sentence:text,supported:true,lexical_overlap:1,missing_entities:[]}],sources:{museum:!structured&&!refusal?[2]:[],web:[],structured}};
     return new Response(new ReadableStream({start(controller){controller.enqueue(enc.encode(evt('status',{pages:[1]})+evt('token',text)+evt('done',{pipeline:p,groundedness:{ok:true}})));setTimeout(()=>{controller.enqueue(enc.encode(evt('scores',scores)));controller.close()},700)}}),{status:200,headers:{'Content-Type':'text/event-stream'}})
    };
   });
   const p=await c.newPage();await p.goto('http://127.0.0.1:5173/artifact/CMA-101358');await p.getByRole('heading',{name:'Shah Jahan'}).waitFor();
   await p.getByLabel('Your question',{exact:true}).fill('What materials were used?');await p.getByRole('button',{name:'Send question'}).click();
   await p.getByText('Checking the answer').waitFor();const faithfulness=p.locator('.visitor-inline-metric').filter({hasText:'Faithfulness 94%'});await faithfulness.waitFor();
   assert(await faithfulness.isVisible());assert(await p.locator('.visitor-inline-metric').filter({hasText:'Est. accuracy 89%'}).isVisible());assert(await p.getByText('Backed by the museum record').isVisible());
   await p.getByText('How was this checked?').click();assert(await p.getByText('Found in the sources').isVisible());assert(await p.locator('.visitor-inline-metric').filter({hasText:'Integrity Passed'}).isVisible());
   assert(await p.locator('body').evaluate(e=>e.scrollWidth<=window.innerWidth));
   await p.locator('.visitor-evidence').scrollIntoViewIfNeeded();await p.screenshot({path:path.join(dir,name+'.png')});
   await p.getByLabel('Your question',{exact:true}).fill('Describe the portrait');await p.getByRole('button',{name:'Send question'}).click();await p.getByText('The museum record describes a portrait.').waitFor();
   await p.getByLabel('Your question',{exact:true}).fill('What is the weather?');await p.getByRole('button',{name:'Send question'}).click();
   await p.locator('.bubble.assistant').filter({hasText:'The museum record describes a portrait.'}).getByText('Museum records p.2').waitFor();
   await p.locator('.bubble.assistant').filter({hasText:'I do not know; this is outside the guide.'}).getByText('Could not verify an answer').waitFor();
   console.log('PASS',name);await c.close();
  }
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});
