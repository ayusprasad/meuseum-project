"""Compare the old tiny/greedy profile with local quality STT on synthetic fixtures.

Adds deterministic attenuated 8 dB SNR copies in memory. Never reads visitor audio.
"""
import argparse, gc, io, json, math, re, sys, time, wave
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.app.voice import stt
from backend.app import config
from faster_whisper import WhisperModel

def words(s): return re.findall(r'[a-z0-9]+',s.lower())

def errors(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]

def wav_bytes(audio):
    out=io.BytesIO()
    with wave.open(out,'wb') as f:
        f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000)
        f.writeframes((np.clip(audio,-1,1)*32767).astype('<i2').tobytes())
    return out.getvalue()

def main():
    p=argparse.ArgumentParser();p.add_argument('--fixtures',type=Path,required=True);a=p.parse_args()
    manifest=json.loads((a.fixtures/'manifest.json').read_text(encoding='utf-8-sig'))
    cases=[];rng=np.random.default_rng(20261207)
    for item in manifest:
        audio=stt.decode_audio((a.fixtures/item['filename']).read_bytes())
        rms=float(np.sqrt(np.mean(audio**2)))
        noise=rng.normal(0,rms/(10**(8/20)),audio.shape).astype(np.float32)
        for variant,arr in [('clean',audio),('attenuated_noise_8db',(audio+noise)*.15)]:
            cases.append((item,variant,wav_bytes(arr)))
    rows=[]
    for profile in ['tiny.en_greedy','small.en_quality']:
        name='tiny.en' if profile.startswith('tiny') else 'small.en'
        if not stt.model_path(name):raise RuntimeError(f'Install {name} in the local cache before comparing')
        started=time.perf_counter()
        model=WhisperModel(str(stt.model_path(name)),device='cpu',compute_type='int8',cpu_threads=2,num_workers=1,local_files_only=True)
        load_ms=round((time.perf_counter()-started)*1000,2)
        if name=='small.en':
            config.STT_MODEL=name;stt._model=model;stt._model_name=name
        for item,variant,data in cases:
            started=time.perf_counter()
            if name=='tiny.en':
                segments,_=model.transcribe(stt.decode_audio(data),language='en',beam_size=1,vad_filter=True,condition_on_previous_text=False)
                text=' '.join(x.text.strip() for x in segments).strip()
            else:
                try:text=stt.transcribe(data)['text']
                except stt.VoiceError:text=''
            ref=words(item['question']);hyp=words(text)
            rows.append({'profile':profile,'id':item['id'],'variant':variant,'voice':item['voice'],
                'reference':item['question'],'text':text,'word_errors':errors(ref,hyp),
                'reference_words':len(ref),'latency_ms':round((time.perf_counter()-started)*1000,2)})
        stt._model=None;stt._model_name=None;del model;gc.collect()
        print(profile,'done; model load ms',load_ms,flush=True)
    summary=[]
    for profile in ['tiny.en_greedy','small.en_quality']:
        for variant in ['clean','attenuated_noise_8db']:
            subset=[r for r in rows if r['profile']==profile and r['variant']==variant]
            times=sorted(r['latency_ms'] for r in subset)
            summary.append({'profile':profile,'variant':variant,'n':len(subset),
                'word_errors':sum(r['word_errors'] for r in subset),'reference_words':sum(r['reference_words'] for r in subset),
                'wer':round(sum(r['word_errors'] for r in subset)/sum(r['reference_words'] for r in subset),4),
                'p50_ms':round(float(np.median(times)),2),'p95_ms':times[math.ceil(.95*len(times))-1]})
    out={'scope':'15 existing synthetic English SAPI fixtures and 15 deterministic attenuated 8 dB SNR copies; not human accent or microphone validation',
        'summary':summary,'rows':rows}
    (ROOT/'docs/stt_quality_comparison.json').write_text(json.dumps(out,indent=2),encoding='utf-8')
    print(json.dumps(summary),flush=True)

if __name__=='__main__':main()
