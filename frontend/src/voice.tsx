import {useCallback,useEffect,useRef,useState} from 'react';

type VoiceConfig={stt_backend:'auto'|'browser'|'server',server_available:boolean,languages:string[]};
type SpeechResult={transcript:string,confidence?:number};
type RecognitionEvent={resultIndex:number,results:{length:number,[index:number]:{isFinal:boolean,[index:number]:SpeechResult}}};
type Recognition={lang:string,interimResults:boolean,continuous:boolean,onstart:(()=>void)|null,onresult:((e:RecognitionEvent)=>void)|null,onerror:((e:{error:string})=>void)|null,onend:(()=>void)|null,start:()=>void,stop:()=>void,abort:()=>void};
type RecognitionCtor=new()=>Recognition;

type CaptureOptions={onText:(text:string)=>void,onFinal:(text:string,confident:boolean)=>void,stopSpeech:()=>void,language:string};
export function useVoiceCapture(options:CaptureOptions){
 const opts=useRef(options);opts.current=options;
 const [config,setConfig]=useState<VoiceConfig|null>(null),[listening,setListening]=useState(false),[starting,setStarting]=useState(false),[status,setStatus]=useState('');
 const [secure,setSecure]=useState(typeof window!=='undefined'&&window.isSecureContext);
 const rec=useRef<Recognition|null>(null),recorder=useRef<MediaRecorder|null>(null),media=useRef<MediaStream|null>(null),timer=useRef<ReturnType<typeof setTimeout>|null>(null),cancelled=useRef(false),requestId=useRef(0),base=useRef(''),abortFetch=useRef<AbortController|null>(null);
 useEffect(()=>{let mounted=true;const ctrl=new AbortController();const tid=window.setTimeout(()=>ctrl.abort(),8000);fetch('/api/voice/config',{signal:ctrl.signal}).then(r=>r.ok?r.json():Promise.reject()).then(x=>{if(mounted)setConfig(x)}).catch(()=>{if(mounted)setConfig({stt_backend:'server',server_available:false,languages:['en-IN']})}).finally(()=>window.clearTimeout(tid));setSecure(window.isSecureContext);return()=>{mounted=false;ctrl.abort();window.clearTimeout(tid)}},[]);
 const stopTracks=()=>{media.current?.getTracks().forEach(t=>t.stop());media.current=null};
 const cleanup=useCallback(()=>{cancelled.current=true;requestId.current++;abortFetch.current?.abort();abortFetch.current=null;if(timer.current)clearTimeout(timer.current);timer.current=null;const r=rec.current;rec.current=null;if(r){try{r.abort()}catch{};r.onstart=null;r.onresult=null;r.onerror=null;r.onend=null}const mr=recorder.current;recorder.current=null;if(mr){try{if(mr.state==='recording')mr.stop()}catch{};mr.ondataavailable=null;mr.onstart=null;mr.onerror=null;mr.onstop=null}stopTracks();if(window.speechSynthesis)window.speechSynthesis.cancel()},[]);
 useEffect(()=>cleanup,[cleanup]);
 const recognitionCtor=()=>{const w=window as unknown as {SpeechRecognition?:RecognitionCtor,webkitSpeechRecognition?:RecognitionCtor};return w.SpeechRecognition||w.webkitSpeechRecognition};
 const browserAvailable=!!recognitionCtor();
 const serverAvailable=!!config?.server_available&&!!navigator.mediaDevices?.getUserMedia&&typeof MediaRecorder!=='undefined';
 // API presence does not mean the browser's remote recognition service works.
 // Prefer the installed local transcriber in auto mode (also works offline).
 const useBrowser=config?.stt_backend==='browser'?browserAvailable:config?.stt_backend==='auto'&&!serverAvailable&&browserAvailable;
 const canListen=secure&&!!config&&(useBrowser||(config.stt_backend!=='browser'&&serverAvailable));
 const reason=!secure?'Microphone needs localhost or HTTPS.':!config?'Checking microphone support…':!canListen?'Speech recognition is unavailable in this browser.':'';
 const stop=()=>{if(rec.current){try{rec.current.stop()}catch{}}else if(recorder.current?.state==='recording')recorder.current.stop()};
 const start=async(currentText:string)=>{
  if(!canListen||starting||rec.current||recorder.current)return;setStarting(true);opts.current.stopSpeech();setStatus('');cancelled.current=false;const id=++requestId.current;base.current=currentText.trim();
  const combine=(t:string)=>[base.current,t.trim()].filter(Boolean).join(' ');
  if(useBrowser){
   const Ctor=recognitionCtor();if(!Ctor){setStarting(false);return}const instance=new Ctor();rec.current=instance;instance.lang=opts.current.language;instance.interimResults=true;instance.continuous=false;
   let finalText='',confidence=0,failed=false;
   instance.onstart=()=>{if(id!==requestId.current)return;setStarting(false);setListening(true);setStatus('Listening…');timer.current=setTimeout(()=>{failed=true;setStatus('No speech detected. Try again.');try{instance.stop()}catch{}},15000)};
   instance.onresult=e=>{let interim='',final='',conf=1,finalCount=0;for(let i=0;i<e.results.length;i++){const r=e.results[i],v=r[0];if(r.isFinal){final+=v.transcript+' ';finalCount++;conf=Math.min(conf,typeof v.confidence==='number'?v.confidence:0)}else interim+=v.transcript+' '};if(final.trim()){finalText=final.trim();confidence=finalCount?conf:0}opts.current.onText(combine(finalText+' '+interim));setStatus('Listening…')};
   instance.onerror=e=>{setStarting(false);setListening(false);failed=true;const messages:Record<string,string>={'not-allowed':'Microphone permission was denied.','service-not-allowed':'Speech permission was denied.','audio-capture':'No microphone was found.','no-speech':'No speech detected. Try again.','network':'Speech recognition could not connect. Try again or type your question.','aborted':'Listening stopped.'};setStatus(messages[e.error]||'Speech recognition stopped. Try again.')};
   instance.onend=()=>{if(timer.current)clearTimeout(timer.current);timer.current=null;if(rec.current===instance)rec.current=null;instance.onstart=null;instance.onresult=null;instance.onerror=null;instance.onend=null;if(id!==requestId.current)return;setStarting(false);setListening(false);if(!cancelled.current&&!failed&&finalText){const text=combine(finalText);opts.current.onText(text);const confident=confidence>=0.65;setStatus(confident?`Transcript ready: ${text}`:`Please check this transcript before sending: ${text}`);opts.current.onFinal(text,confident)}else if(!failed&&!cancelled.current)setStatus('No speech detected. Try again.')};
   try{instance.start()}catch{rec.current=null;setStarting(false);setListening(false);setStatus('Could not start speech recognition.')};return;
  }
  try{
   const stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:{ideal:1},echoCancellation:true,noiseSuppression:true,autoGainControl:true}});if(id!==requestId.current){stream.getTracks().forEach(t=>t.stop());return}media.current=stream;
   const mime=['audio/webm;codecs=opus','audio/ogg;codecs=opus','audio/mp4'].find(t=>MediaRecorder.isTypeSupported(t));
   const instance=new MediaRecorder(stream,{...(mime?{mimeType:mime}:{}),audioBitsPerSecond:128000});recorder.current=instance;let chunks:BlobPart[]=[];let size=0,tooLarge=false;
   instance.ondataavailable=e=>{if(e.data.size){size+=e.data.size;if(size>2*1024*1024){tooLarge=true;if(instance.state==='recording')instance.stop()}else chunks.push(e.data)}};
   instance.onstart=()=>{if(id!==requestId.current)return;setStarting(false);setListening(true);setStatus('Listening locally… Speak, then press Stop to transcribe (15 seconds maximum).');timer.current=setTimeout(()=>{if(instance.state==='recording')instance.stop()},14900)};
   instance.onerror=()=>{setStatus('Microphone recording failed.');cancelled.current=true;stopTracks();setStarting(false);setListening(false)};
   instance.onstop=async()=>{if(timer.current)clearTimeout(timer.current);timer.current=null;stopTracks();if(recorder.current===instance)recorder.current=null;if(id!==requestId.current||cancelled.current)return;setListening(false);if(tooLarge){setStatus('Recording is too large. Try a shorter question.');return}if(!chunks.length){setStatus('No speech detected. Try again.');return}setStatus('Transcribing locally…');const abort=new AbortController();abortFetch.current=abort;const sttTimer=window.setTimeout(()=>abort.abort(),30000);try{const blob=new Blob(chunks,{type:instance.mimeType||'audio/webm'});chunks=[];const response=await fetch('/api/stt',{method:'POST',headers:{'Content-Type':blob.type},body:blob,signal:abort.signal});abortFetch.current=null;const result=await response.json();if(!response.ok)throw new Error(result.message||result.detail||'Local transcription failed.');if(id!==requestId.current)return;const text=combine(result.text||'');if(!result.text?.trim()){setStatus('No speech detected. Try again.');return}opts.current.onText(text);const confident=typeof result.confidence==='number'&&result.confidence>=0.65;setStatus(confident?`Transcript ready: ${text}`:`Please check this transcript before sending: ${text}`);opts.current.onFinal(text,confident)}catch(e){if(id===requestId.current)setStatus(e instanceof Error?e.message:'Local transcription failed.')}finally{window.clearTimeout(sttTimer)}};
   instance.start(200);
  }catch(e){recorder.current=null;stopTracks();setStarting(false);setListening(false);const name=e instanceof DOMException?e.name:'';setStatus(name==='NotAllowedError'?'Microphone permission was denied.':name==='NotFoundError'?'No microphone was found.':name==='SecurityError'?'Microphone needs localhost or HTTPS.':'Microphone is unavailable.');}
 };
 const cancel=()=>{cleanup();setStarting(false);setListening(false)};return {listening,starting,status,canListen,reason,start,stop,cancel,cleanup,usingBrowser:useBrowser};
}

export function cleanSpeech(text:string){return text.replace(/https?:\/\/\S+/gi,' ').replace(/\[(?:W\d+|p(?:age)?\.?\s*\d+(?:\s*[,–-]\s*\d+)*)\]|\(\s*p(?:age)?\.?\s*\d+\s*\)/gi,' ').replace(/!\[([^\]]*)\]\([^)]*\)/g,'$1').replace(/\[([^\]]+)\]\([^)]*\)/g,'$1').replace(/[`*_#>~]/g,' ').replace(/\s+/g,' ').trim()}
function splitSpeech(text:string){const sentences=cleanSpeech(text).match(/[^.!?]+[.!?]+|[^.!?]+$/g)||[];return sentences.flatMap(s=>{const parts:string[]=[];let t=s.trim();while(t.length>230){let n=t.lastIndexOf(' ',230);if(n<80)n=230;parts.push(t.slice(0,n));t=t.slice(n).trim()}if(t)parts.push(t);return parts})}
export function useSpeaker(language:string){
 const [active,setActive]=useState<string|null>(null),[state,setState]=useState<'idle'|'playing'|'paused'>('idle'),[hint,setHint]=useState('');
 const generation=useRef(0),activeRef=useRef<string|null>(null),voiceList=useRef<SpeechSynthesisVoice[]>([]),pending=useRef<number|null>(null);
 useEffect(()=>{if(!('speechSynthesis'in window))return;const load=()=>{voiceList.current=window.speechSynthesis.getVoices()};load();window.speechSynthesis.addEventListener('voiceschanged',load);return()=>{window.speechSynthesis.removeEventListener('voiceschanged',load);window.speechSynthesis.cancel()}},[]);
 const stop=useCallback(()=>{generation.current++;if(pending.current!==null){window.clearTimeout(pending.current);pending.current=null}if('speechSynthesis'in window)window.speechSynthesis.cancel();activeRef.current=null;setActive(null);setState('idle')},[]);
 const speak=useCallback((id:string,text:string)=>{stop();setHint('');if(!('speechSynthesis'in window)){setHint('Speech playback is unavailable in this browser.');return}const serial=++generation.current;const begin=()=>{if(serial!==generation.current)return;const voices=voiceList.current=window.speechSynthesis.getVoices();const lang=language.toLowerCase(),prefix=lang.split('-')[0];const voice=voices.find(v=>v.lang.toLowerCase()===lang)||voices.find(v=>v.lang.toLowerCase().split('-')[0]===prefix);if(!voice){setHint('No voice is installed for this language.');return}const parts=splitSpeech(text);if(!parts.length)return;activeRef.current=id;setActive(id);setState('playing');let index=0;const next=()=>{if(serial!==generation.current)return;if(index>=parts.length){activeRef.current=null;setActive(null);setState('idle');return}const u=new SpeechSynthesisUtterance(parts[index++]);u.lang=voice.lang;u.voice=voice;u.onend=next;u.onerror=()=>{if(serial===generation.current){activeRef.current=null;setActive(null);setState('idle');setHint('Could not play this answer.')}};window.speechSynthesis.speak(u)};next()};if(window.speechSynthesis.getVoices().length)begin();else{const listener=()=>{window.speechSynthesis.removeEventListener('voiceschanged',listener);if(pending.current!==null)window.clearTimeout(pending.current);pending.current=null;begin()};window.speechSynthesis.addEventListener('voiceschanged',listener,{once:true});pending.current=window.setTimeout(()=>{window.speechSynthesis.removeEventListener('voiceschanged',listener);pending.current=null;begin()},1000)}},[language,stop]);
 const pause=()=>{if(state==='playing'){window.speechSynthesis.pause();setState('paused')}else if(state==='paused'){window.speechSynthesis.resume();setState('playing')}};
 return {active,state,hint,speak,pause,stop};
}
