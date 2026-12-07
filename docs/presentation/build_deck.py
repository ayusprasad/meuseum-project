"""Build, export once through PowerPoint, and contact-sheet the documentation deck.

Uses existing evidence only; never invokes the application, tests or benchmarks.
"""
from pathlib import Path
import subprocess
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from PIL import Image, ImageOps, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
BG, PANEL, CREAM, MUTED, ACCENT, LINE = '18231E','202E27','E7EBDF','C2CCC0','E59B7E','40564A'
HEAD, BODY = 'Georgia', 'Calibri'
P = Presentation()
P.slide_width, P.slide_height = Inches(13.333333), Inches(7.5)
claims = []

def color(s): return RGBColor.from_string(s)

def text(s,x,y,w,h,value,size=17,fill=CREAM,font=BODY,bold=False,align=PP_ALIGN.LEFT):
    box=s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf=box.text_frame; tf.word_wrap=True
    tf.margin_left=tf.margin_right=Inches(.025)
    tf.margin_top=tf.margin_bottom=Inches(.025)
    for i,line in enumerate(value.split('\n')):
        p=tf.paragraphs[0] if i==0 else tf.add_paragraph()
        p.text=line; p.font.name=font; p.font.size=Pt(size)
        p.font.color.rgb=color(fill); p.font.bold=bold; p.alignment=align
        p.space_after=Pt(8)
    return box

def rect(s,x,y,w,h,fill=PANEL):
    b=s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x),Inches(y),Inches(w),Inches(h))
    b.fill.solid(); b.fill.fore_color.rgb=color(fill); b.line.color.rgb=color(LINE)
    return b

def line(s,x1,y1,x2,y2,arrow=False,both=False):
    c=s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT,Inches(x1),Inches(y1),Inches(x2),Inches(y2))
    c.line.color.rgb=color(ACCENT); c.line.width=Pt(1.6)
    if arrow:
        e=OxmlElement('a:tailEnd'); e.set('type','triangle'); c._element.spPr.get_or_add_ln().append(e)
    if both:
        e=OxmlElement('a:headEnd'); e.set('type','triangle'); c._element.spPr.get_or_add_ln().append(e)
    return c

def node(s,x,y,w,h,label,sub=''):
    rect(s,x,y,w,h)
    text(s,x+.13,y+.12,w-.26,.45,label,17,ACCENT,bold=True,align=PP_ALIGN.CENTER)
    if sub: text(s,x+.13,y+.7,w-.26,h-.78,sub,16,align=PP_ALIGN.CENTER)

def slide(title,sub,notes,sources):
    s=P.slides.add_slide(P.slide_layouts[6]); s.background.fill.solid(); s.background.fill.fore_color.rgb=color(BG)
    n=len(P.slides)
    t=text(s,.62,.42,12.05,.65,title,32,font=HEAD); t.name='Title'
    if sub:
        t=text(s,.65,1.15,12,.55,sub,17,MUTED); t.name='Subtitle'
    text(s,.65,7.03,11.4,.3,'MUSEUM GUIDE',14,MUTED)
    text(s,12,7.03,.65,.3,f'{n:02}',14,ACCENT,align=PP_ALIGN.RIGHT)
    s.notes_slide.notes_text_frame.text=notes+'\nSources: '+ '; '.join(sources)
    claims.append((n,title,sources))
    return s

def table(s,headers,rows,widths,y=1.95,rowh=.72,size=16):
    t=s.shapes.add_table(len(rows)+1,len(headers), Inches(.65),Inches(y),Inches(12.03),Inches(rowh*(len(rows)+1))).table
    for c,w in zip(t.columns,widths): c.width=Inches(w)
    for i,row in enumerate([headers]+rows):
        for j,value in enumerate(row):
            cell=t.cell(i,j); cell.fill.solid(); cell.fill.fore_color.rgb=color(LINE if i==0 else (PANEL if i%2 else BG))
            cell.margin_left=cell.margin_right=Inches(.13); cell.margin_top=cell.margin_bottom=Inches(.07)
            cell.vertical_anchor=MSO_ANCHOR.MIDDLE
            cell.text=value
            for p in cell.text_frame.paragraphs:
                p.font.name=BODY;p.font.size=Pt(size);p.font.bold=(i==0);p.font.color.rgb=color(CREAM)
    return t

def photo(s,path,x,y,w,h):
    with Image.open(path) as im: iw,ih=im.size
    scale=min(w/iw,h/ih); pw,ph=iw*scale,ih*scale
    s.shapes.add_picture(str(path),Inches(x+(w-pw)/2),Inches(y+(h-ph)/2),width=Inches(pw),height=Inches(ph))

def build():
    s=slide('Museum Guide','',
        'Museum Guide lets visitors scan an object and explore its collection record through questions. This presentation describes the existing implementation and its documented limitations.',
        ['README.md','frontend/src/main.tsx','frontend/src/ScanPage.tsx'])
    text(s,.9,2.15,8.8,1,'Every object has a story',40,ACCENT,HEAD)
    text(s,.95,3.5,9.8,1.3,'Scan an artifact. Explore its record.\nAsk your own questions.',26)
    text(s,.98,5.5,10.6,.8,'A local museum companion with visible sources and answer checks',19,MUTED)

    s=slide('The problem','Visitors bring questions that a printed label cannot answer',
        'A label or PDF can identify an object but cannot respond to an individual visitor. A generic chatbot can invent details, so this project keeps answers connected to museum records.', ['README.md','docs/eval_report.md'])
    for i,(h,b) in enumerate([
        ('Labels have limited space','Visitors want to ask about materials, makers, dates and meaning.'),
        ('PDFs are hard to explore in a gallery','Finding the relevant object and passage takes effort.'),
        ('Generated answers can be wrong','The museum needs evidence, visible sources and safe refusals.')]):
        y=2+i*1.4
        text(s,.75,y,3.4,.85,h,22,ACCENT,HEAD);text(s,4.5,y+.03,7.8,.95,b,21)

    s=slide('Who it serves','Several ways to explore the same collection record',
        'Visitors can scan, read and ask questions, while educators can use object records in discussion. Staff can review imported content through the ingest report; voice users have speech controls in supported browsers.', ['README.md','frontend/src/ArtifactPage.tsx','frontend/src/voice.tsx','ingest/__main__.py'])
    table(s,['Audience','Supported use'],[
        ['Visitors, families and students','Scan or upload a QR image; explore object details and questions.'],
        ['Museum staff and curators','Review extracted records and flags in the ingest report.'],
        ['Educators','Use the collection record and suggested questions in discussion.'],
        ['People who prefer voice','Speak a question and read an answer aloud in supported browsers.']],[3.45,8.58],rowh=1.02,size=19)

    s=slide('From object to conversation','Scan → match → artifact card → two-line summary → chat',
        'The scanner waits for an explicit Scan QR code click; upload and paste offer camera-free alternatives. The artifact page shows the record, a short summary and the same chat path for typed or spoken questions.', ['frontend/src/ScanPage.tsx','frontend/src/ArtifactPage.tsx','docs/screenshots/camera-idle-desktop.png','docs/screenshots/final/artifact-light-1366x768.png'])
    photo(s,ROOT/'docs/screenshots/camera-idle-desktop.png',.65,2.03,5.85,3.88)
    photo(s,ROOT/'docs/screenshots/final/artifact-light-1366x768.png',6.78,2.03,5.85,3.88)
    text(s,.75,6.15,5.7,.6,'Start with Scan QR code or an image',18,ACCENT)
    text(s,6.85,6.15,5.7,.6,'Explore the artifact and ask a question',18,ACCENT)

    s=slide('Technology stack','Package versions are copied from the existing lock files',
        'The frontend is React and Vite, with a FastAPI backend and local retrieval and generation. Model identifiers are configured names; the lock files do not pin every machine-learning component.', ['frontend/pnpm-lock.yaml','requirements.lock','backend/app/rag/local_models.py','docs/eval_report.md','backend/app/voice/stt.py'])
    table(s,['Group','Packages and models'],[
        ['Frontend','React 18.3.1; React Router 6.30.6; Vite 5.4.21; TypeScript 5.9.3; jsQR 1.4.0'],
        ['Backend','FastAPI 0.165.0; Uvicorn 0.55.0; Python'],
        ['Retrieval','BAAI/bge-small-en-v1.5; cross-encoder/ms-marco-MiniLM-L-6-v2'],
        ['Generation and stores','Ollama museum-guide:1.5b; SQLite WAL; FAISS; BM25'],
        ['Voice and ingestion','Web Speech API; faster-whisper tiny.en; PyMuPDF; zxing-cpp 3.2.0.post1'],
        ['Testing and tooling','Playwright 1.65.2; pytest; python-pptx 1.0.2']],[2.8,9.23],y=1.9,rowh=.66,size=16)

    s=slide('Browser and backend pipeline','REST requests load records; Server-Sent Events deliver the answer',
        'The UI matches a QR through /api/match and loads a record through /api/artifacts/{id}. Questions use /api/chat, whose SSE response carries status, tokens, sources, completion and scores.', ['backend/app/main.py','frontend/src/ArtifactPage.tsx','README.md'])
    node(s,.65,2.12,2.55,1.45,'React / Vite','Scan, artifact, chat')
    node(s,4.25,2.12,4.25,1.45,'REST + SSE','/api/match • /api/artifacts/{id}\n/api/chat')
    node(s,9.55,2.12,3.1,1.45,'FastAPI','Orchestrate the request')
    line(s,3.25,2.85,4.2,2.85,True,True);line(s,8.55,2.85,9.5,2.85,True,True)
    for i,(h,b) in enumerate([('SQLite','Records and hashes'),('Vector store','Artifact-scoped FAISS'),('Ollama','Local generation'),('Web provider','Wikipedia / fallbacks')]):
        x=.65+i*3.08;node(s,x,4.65,2.78,1.35,h,b)
        line(s,11.08,3.6,11.08,4.15);line(s,x+1.39,4.15,11.08,4.15);line(s,x+1.39,4.15,x+1.39,4.6,True)
    text(s,.8,6.38,11.8,.4,'Streamed events: status → token → sources → done → scores',19,ACCENT,align=PP_ALIGN.CENTER)

    s=slide('Offline ingestion pipeline','Prepare the collection before a visitor scans an object',
        'Ingestion extracts PDF text, images and QR candidates, then associates them with artifact records. Structured content and chunks feed storage and retrieval, while the report flags records for review; BM25 is built from the stored corpus at retrieval time.', ['ingest/__main__.py','ingest/enrich.py','ingest/vectorize.py','backend/app/rag/retrieve.py'])
    items=[('PDFs','Collection documents'),('Extract','Text, images, QR'),('Link QR','Normalize artifact ID'),('Enrich','Details and summary'),('Index corpus','Chunks and embeddings'),('Store + review','SQLite, FAISS, report')]
    for i,(h,b) in enumerate(items):
        col=i%3;row=i//3;x=.8+col*4.15;y=2.15+row*2.12
        node(s,x,y,3.42,1.42,h,b)
        if col<2:line(s,x+3.48,y+.7,x+4.05,y+.7,True)
    line(s,11.38,3.6,11.38,3.93);line(s,2.51,3.93,11.38,3.93);line(s,2.51,3.93,2.51,4.22,True)
    text(s,.9,6.35,11.65,.4,'BM25 reads stored chunks; the ingest report supports content review',17,MUTED,align=PP_ALIGN.CENTER)

    s=slide('Corrective RAG','Retrieve and grade evidence before choosing how to answer',
        'CORRECT evidence stays local, while AMBIGUOUS evidence triggers parallel same-PDF expansion and eligible web search. INCORRECT evidence can be rewritten and retried before web search or refusal; non-empty verified evidence passes the integrity gate before generation.', ['backend/app/main.py','backend/app/rag/crag.py','backend/app/rag/grade.py','backend/app/rag/context.py','backend/app/rag/web_fallback.py','backend/app/rag/integrity.py'])
    node(s,.75,1.94,3.35,1.08,'Retrieve','Artifact-scoped FAISS + BM25')
    node(s,5,1.94,3.35,1.08,'Grade','Cross-encoder relevance')
    line(s,4.15,2.48,4.95,2.48,True)
    branches=[('CORRECT','Refine local sentences'),('AMBIGUOUS','Expand same PDF + web\nin parallel when eligible'),('INCORRECT','Rewrite + retry; then\nexpand, web or refuse')]
    for i,(h,b) in enumerate(branches):
        x=.75+i*4.2;node(s,x,3.65,3.4,1.5,h,b)
        line(s,6.68,3.07,6.68,3.32);line(s,x+1.7,3.32,6.68,3.32);line(s,x+1.7,3.32,x+1.7,3.6,True)
        line(s,x+1.7,5.2,x+1.7,5.47);line(s,2.45,5.47,x+1.7,5.47)
    line(s,2.45,5.47,2.45,5.8,True)
    for i,h in enumerate(['Integrity gate','Stream answer','Scores']):
        x=.75+i*4.2;node(s,x,5.85,3.4,.73,h)
        if i<2:line(s,x+3.45,6.2,x+4.15,6.2,True)

    s=slide('Pipeline steps: ingestion','Step | what it does | implementation file',
        'The ingestion command owns extraction, record association, chunk persistence and the review report. Enrichment prepares visitor-facing content, and vectorization writes a separate FAISS index for each artifact.', ['ingest/__main__.py','ingest/enrich.py','ingest/vectorize.py','backend/app/rag/retrieve.py'])
    table(s,['Step','What it does','File'],[
        ['Extract','Read PDF text, images and QR candidates.','ingest/__main__.py'],
        ['Associate','Normalize QR payloads and link the artifact.','ingest/__main__.py'],
        ['Enrich','Extract details, summary and questions.','ingest/enrich.py'],
        ['Chunk and persist','Store records, pages, images and QR output.','ingest/__main__.py'],
        ['Embed and index','Write per-artifact FAISS indexes.','ingest/vectorize.py'],
        ['Report / BM25','Create review report; rank stored chunks at runtime.','ingest/__main__.py\napp/rag/retrieve.py']],[2.05,6.0,3.98],rowh=.65,size=16)

    s=slide('Pipeline steps: runtime and CRAG','Step | what it does | implementation file',
        'Field questions can take the structured fast path without generation; warm-up and eligible cache hits reduce repeat work. Other requests retrieve, grade and refine evidence, pass the integrity gate, generate and post-check the answer, then emit scores.', ['backend/app/main.py','backend/app/rag/structured.py','backend/app/rag/local_models.py','backend/app/rag/crag.py','backend/app/rag/context.py','backend/app/rag/integrity.py','backend/app/rag/generate.py','backend/app/scoring/scorer.py'])
    table(s,['Step','What it does','File (under backend/)'],[
        ['Fast path / cache','Answer fields directly; warm and reuse eligible results.','app/main.py\napp/rag/structured.py'],
        ['Retrieve / grade','Combine scoped FAISS and BM25; assign CRAG band.','app/rag/local_models.py\napp/rag/crag.py'],
        ['Refine / correct','Keep sentences; expand, rewrite, search or refuse.','app/rag/context.py\napp/rag/web_fallback.py'],
        ['Gate','Verify stored identity, hashes and verbatim prompt text.','app/rag/integrity.py'],
        ['Generate / check','Stream tokens and verify usage and non-empty output.','app/rag/generate.py\napp/main.py'],
        ['Score','Emit faithfulness and estimated accuracy after done.','app/scoring/scorer.py']],[2.05,6.0,3.98],rowh=.65,size=16)

    s=slide('Trust features and visitor tools','Keep evidence visible and make the guide easy to use',
        'The integrity gate checks provenance, while automatic scores and visible citations help visitors inspect an answer. Camera controls, image input and voice support improve access, but physical camera, microphone, speaker and phone checks remain manual.', ['README.md','backend/app/rag/integrity.py','backend/app/scoring/scorer.py','backend/app/rag/web_fallback.py','frontend/src/ScanPage.tsx','frontend/src/voice.tsx','docs/verification_report.md','docs/web_proof.md'])
    text(s,.8,2.02,5.65,.5,'Evidence and safeguards',23,ACCENT,HEAD)
    text(s,.8,2.8,5.65,3.8,'Stored IDs, scope, hashes and prompt text\nFaithfulness and estimated accuracy\nRefusals for unsupported questions\nInternet badge and source links\nSSRF and injection protections',20)
    text(s,7,2.02,5.55,.5,'Visitor controls',23,ACCENT,HEAD)
    text(s,7,2.8,5.55,3.8,'Camera starts on Scan QR code\nUpload, paste and drag/drop QR images\nVoice questions use the same chat API\nRead-aloud playback controls\nKeyboard focus and accessible labels',20)
    text(s,.8,6.35,11.7,.45,'Automatic checks do not guarantee factual accuracy; verify weak answers with staff',17,ACCENT)

    s=slide('Results, limitations and next steps','Existing measurements, measured on a local CPU-class PC',
        'These figures are copied from existing reports; no new evaluation or benchmark was run for this deck. The web path is live, but its documented answer quality is poor, so source relevance, human review and physical-device checks remain priorities.', ['docs/eval_report.md','docs/verification_report.md','docs/local_llm.md','docs/web_proof.md'])
    text(s,.75,1.95,6,.45,'Held-out quality',22,ACCENT,HEAD)
    text(s,.75,2.58,6,3.5,'Answerable: 112/156, 71.8%\n95% CI 64.3–78.3%\nDecision: 148/192, 77.1%\n95% CI 70.6–82.5%\nCorrect refusal: 36/36, 100%\n95% CI 90.4–100%\nIntegrity: 192/192, 100%\nFalse refusal: 30/156, 19.2%',17)
    text(s,7,1.95,5.65,.45,'Latency and limitations',22,ACCENT,HEAD)
    text(s,7,2.58,5.65,2.5,'Warm TTFT, n=30: p50/p95\n1994.92 / 2972.36 ms\nGate, n=30: 5.27 / 5.56 ms\nManual web review: 9/10 vague or wrong\nScores do not guarantee factual accuracy',17)
    text(s,7,5.1,5.65,1.3,'Future: improve source relevance, add curator review, and verify real devices',18,ACCENT)
    text(s,.8,6.5,11.7,.3,'Held-out run used web off; web review is a separate sample with cached Wikipedia provenance',14,MUTED)

    assert len(P.slides)==12
    OUT.mkdir(parents=True,exist_ok=True)
    P.save(OUT/'Museum_Guide.pptx')
    make_fact_check()

def make_fact_check():
    lines=['# Museum Guide presentation fact check','',
        'This docs-only deck uses the existing working-tree sources below. No tests, evals, benchmarks or new runtime measurements were run for this presentation. Existing app changes from the preceding task were preserved and excluded from this presentation commit.','',
        'The UI name **Museum Guide** is used; the README title is Museum Artifact Guide. Audience and problem statements describe the intended product use, not survey findings. Future scope is proposed work, not shipped capability.','',
        '## Slide-by-slide claims and sources','']
    for n,title,files in claims:
        lines += [f'### {n}. {title}','']
        for f in files:
            lines.append(f'- [{f}](../../{f})')
        lines.append('')
    lines += ['## Exact figures and package versions','',
        '| Claim | Source |','| --- | --- |',
        '| React 18.3.1; React Router 6.30.6; Vite 5.4.21; TypeScript 5.9.3; jsQR 1.4.0; Playwright 1.65.2 | `frontend/pnpm-lock.yaml` |',
        '| FastAPI 0.165.0; Uvicorn 0.55.0; zxing-cpp 3.2.0.post1; python-pptx 1.0.2 | `requirements.lock` |',
        '| BAAI/bge-small-en-v1.5; cross-encoder/ms-marco-MiniLM-L-6-v2 | `backend/app/rag/local_models.py` constants and `docs/eval_report.md` execution mode |',
        '| Ollama museum-guide:1.5b; faster-whisper tiny.en | `docs/eval_report.md`; `backend/app/voice/stt.py`; `docs/verification_report.md` |',
        '| Answerable 112/156 = 71.8%, Wilson 95% CI 64.3–78.3% | `docs/eval_report.md`, Overall summary |',
        '| Decision 148/192 = 77.1%, Wilson 95% CI 70.6–82.5% | `docs/eval_report.md`, Overall summary |',
        '| Correct refusal 36/36 = 100%, Wilson 95% CI 90.4–100% | `docs/eval_report.md`, Overall summary |',
        '| Integrity 192/192 = 100%; false refusal 30/156 = 19.2% | `docs/eval_report.md`, Overall summary |',
        '| Warm TTFT n=30, p50/p95 1994.92/2972.36 ms; gate n=30, 5.27/5.56 ms | `docs/verification_report.md`, Latency summary; `docs/local_llm.md`, Interleaved Part 1 re-measurement |',
        '| Manual web review: 9/10 vague or wrong; cached sources have original Wikipedia request provenance | `docs/web_proof.md`, opening and Quality review |',
        '| Local CPU-class PC qualifier | `docs/local_llm.md`, hardware table: Intel Core i5-12500H, integrated graphics; local measurement scopes |',
        '| Two-line summary in journey | `frontend/src/ArtifactPage.tsx`; `ingest/enrich.py` short-summary handling; layout can wrap differently by viewport |','',
        '## Scope and limitations','',
        '- Held-out quality figures were measured with web fallback and answer caching disabled; do not apply them to web answers.',
        '- Quality labels are deterministic heuristics, not expert adjudication. The faithfulness scorer is a lexical/entity check, not semantic entailment.',
        '- The warm latency sample has 30 interleaved generated pairs, shared hardware and model-cache effects. It is not production performance or proof of no regression.',
        '- The newer `docs/web_proof.md` supersedes older live-web SKIPPED notes in evaluation/verification reports only for its separate 12-case live proof. Its final ten web requests used cached passages; original traces document real provider requests.',
        '- No multilingual support is claimed. Real webcam LED, phone camera, mic and speaker checks remain unverified in the existing reports.',
        '- BM25 is constructed from stored chunks during retrieval (`backend/app/rag/retrieve.py`), rather than persisted as a separate ingest-time index.',
        '- Native editable tables, text, shapes and connectors are used; the two UI captures are existing screenshots.',
        '- Palette comes from the dark theme in `frontend/src/style.css`: #18231e, #202e27, #e7ebdf, #e59b7e. Georgia and Calibri follow the requested presentation design.',
        '- Diagram source: `backend/app/main.py` orchestrates REST/SSE and the CRAG branches; `rag/context.py` selects verified sentences; `rag/integrity.py` gates generation; `scoring/scorer.py` supplies scores.',
        '- Security and refusal controls reduce risk; this deck makes no claim that they eliminate hallucinations or every attack.','',
        '## Visual review','',
        'PowerPoint COM exported the 12-slide deck once to PDF and PNGs. The single contact sheet is `contact-sheet.png`; review status is recorded after visual inspection.','']
    (OUT/'FACT_CHECK.md').write_text('\n'.join(lines),encoding='utf-8')

def export():
    deck=str(OUT/'Museum_Guide.pptx').replace("'","''")
    pdf=str(OUT/'Museum_Guide.pdf').replace("'","''")
    png=str(OUT/'rendered').replace("'","''")
    ps=f"""$ErrorActionPreference='Stop'
$pp=New-Object -ComObject PowerPoint.Application
try {{
  $p=$pp.Presentations.Open('{deck}', -1, 0, 0)
  try {{ $p.SaveAs('{pdf}',32); $p.Export('{png}','PNG',1600,900) }} finally {{ $p.Close() }}
}} finally {{ $pp.Quit() }}
"""
    subprocess.run(['powershell','-NoProfile','-Command',ps],check=True,capture_output=True,text=True)
    files=sorted((OUT/'rendered').glob('*.PNG'),key=lambda p:int(''.join(filter(str.isdigit,p.stem))))
    if not files: files=sorted((OUT/'rendered').glob('*.png'),key=lambda p:int(''.join(filter(str.isdigit,p.stem))))
    assert len(files)==12,files
    sheet=Image.new('RGB',(2400,1952),'#101914');draw=ImageDraw.Draw(sheet)
    font=ImageFont.truetype('C:/Windows/Fonts/calibri.ttf',24)
    for i,f in enumerate(files):
        x=(i%3)*800;y=(i//3)*488
        with Image.open(f) as im: sheet.paste(ImageOps.contain(im.convert('RGB'),(784,441)),(x+8,y+8))
        draw.text((x+15,y+453),f'Slide {i+1}',fill='#e7ebdf',font=font)
    sheet.save(OUT/'contact-sheet.png')
    print('Created 12-slide PPTX, PDF, rendered PNGs, contact sheet, and FACT_CHECK.md')

if __name__=='__main__':
    build();export()
