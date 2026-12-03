import hashlib, html, json, os, re, sqlite3, sys
from pathlib import Path
from io import BytesIO
import pymupdf as fitz
from PIL import Image
from backend.app import config  # Loads the optional project .env before reading settings.
from backend.app.qr.util import decode_image, normalize

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
LABELS = {'ACCESSION NUMBER':'Accession number', 'DATE':'Date', 'MAKER':'Maker', 'CULTURE OR PLACE':'Culture or place', 'MATERIALS AND TECHNIQUE':'Materials and technique', 'DIMENSIONS':'Dimensions', 'OBJECT TYPE':'Object type', 'COLLECTION':'Collection', 'MEDIUM':'Medium'}

def parse_profile(text, ident):
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    try:
        i = next(i for i,x in enumerate(lines) if re.fullmatch(r'Page\s+1',x,re.I)) + 1
        j = next(j for j in range(i,len(lines)) if lines[j] in ('The Cleveland Museum of Art','The Walters Art Museum'))
        title = ' '.join(lines[i:j])
    except StopIteration:
        title = ident
    details = {}
    for i, line in enumerate(lines):
        if line in LABELS:
            values = []
            for v in lines[i+1:]:
                if v in LABELS or v in {'About the work','Curator’s note','Curator\'s note','Other catalogue details','About the maker','Description'}: break
                values.append(v)
            if values: details[LABELS[line]] = ' '.join(values)
    return title, details

def main():
    source = Path(os.environ.get('DATASET_DIR',''))
    if not os.environ.get('DATASET_DIR') or not source.is_dir():
        raise SystemExit('Set DATASET_DIR to the directory containing the PDFs.')
    DATA.mkdir(exist_ok=True)
    for folder in ('images','qrs'): (DATA / folder).mkdir(exist_ok=True)
    override_path = DATA/'qr_overrides.json'
    if not override_path.exists(): override_path.write_text('{}',encoding='utf8')
    overrides = json.loads(override_path.read_text(encoding='utf8'))
    db = sqlite3.connect(DATA/'museum.db')
    db.executescript('''CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, pdf TEXT, hash TEXT, payload TEXT, normalized TEXT, title TEXT, details TEXT, summary TEXT, questions TEXT, confidence TEXT, issue TEXT); CREATE TABLE IF NOT EXISTS chunks (artifact_id TEXT, page INTEGER, section TEXT, text TEXT);''')
    count=0
    for path in sorted(source.glob('*.pdf')):
        ident=path.stem.split('_')[0]
        raw=path.read_bytes()
        digest=hashlib.sha256(raw + (json.dumps(overrides[ident],sort_keys=True).encode() if ident in overrides else b'')).hexdigest()
        previous=db.execute('SELECT hash FROM artifacts WHERE id=?',(ident,)).fetchone()
        if previous and previous[0]==digest and (DATA/'images'/f'{ident}.webp').exists() and (DATA/'qrs'/f'{ident}.png').exists(): continue
        doc=fitz.open(path)
        first=doc[0]; last=doc[-1]
        first_text=first.get_text('text'); final_text=last.get_text('text')
        title,details=parse_profile(first_text,ident)
        issues=[]
        candidates=first.get_image_info(xrefs=True)
        if len(candidates)!=1: issues.append(f'{len(candidates)} first-page images')
        if candidates:
            info=max(candidates,key=lambda x:(x['bbox'][2]-x['bbox'][0])*(x['bbox'][3]-x['bbox'][1]))
            if info['xref']:
                image=Image.open(BytesIO(doc.extract_image(info['xref'])['image'])).convert('RGB')
            else:
                image=Image.open(BytesIO(first.get_pixmap(clip=info['bbox'],matrix=fitz.Matrix(2,2)).tobytes('png'))).convert('RGB')
            image.thumbnail((1200,1200)); image.save(DATA/'images'/f'{ident}.webp','WEBP',quality=85)
        else:
            issues.append('No first-page image'); Image.new('RGB',(600,600),'#eee9df').save(DATA/'images'/f'{ident}.webp')
        pix=last.get_pixmap(matrix=fitz.Matrix(2,2),alpha=False)
        page_img=Image.open(BytesIO(pix.tobytes('png')))
        import zxingcpp
        codes=zxingcpp.read_barcodes(page_img,formats=zxingcpp.BarcodeFormat.QRCode)
        if len(codes)!=1: issues.append(f'{len(codes)} QR codes on final page')
        payload=codes[0].text if len(codes)==1 else ''
        if codes:
            p=codes[0].position; xs=[p.top_left.x,p.top_right.x,p.bottom_left.x,p.bottom_right.x]; ys=[p.top_left.y,p.top_right.y,p.bottom_left.y,p.bottom_right.y]; margin=24
            page_img.crop((max(0,min(xs)-margin),max(0,min(ys)-margin),min(page_img.width,max(xs)+margin),min(page_img.height,max(ys)+margin))).save(DATA/'qrs'/f'{ident}.png')
        else: Image.new('RGB',(200,200),'white').save(DATA/'qrs'/f'{ident}.png')
        if ident.lower() not in payload.lower() or ident not in first_text or ident not in final_text: issues.append('Identifier mismatch')
        if ident in overrides:
            payload=overrides[ident]; issues.append('Manual QR override applied; review')
        # Conservative, source-derived fallback when no LLM is configured.
        summary=f'{title} is an object in the museum collection. '
        if details.get('Date'): summary+=f"The record dates it to {details['Date']}."
        elif details.get('Culture or place'): summary+=f"The record identifies its culture or place as {details['Culture or place']}."
        else: summary+='Explore its catalogue record below.'
        questions=['What materials were used?', 'When and where was it made?', 'What does the museum say about this work?']
        db.execute('DELETE FROM chunks WHERE artifact_id=?',(ident,))
        for page_num,page in enumerate(doc):
            if page_num==len(doc)-1: continue
            text=' '.join(page.get_text('text').split())
            words=text.split()
            for start in range(0,len(words),180):
                chunk=' '.join(words[max(0,start-35):start+220])
                if chunk: db.execute('INSERT INTO chunks VALUES (?,?,?,?)',(ident,page_num+1,'catalogue',chunk))
        db.execute('INSERT OR REPLACE INTO artifacts VALUES (?,?,?,?,?,?,?,?,?,?,?)',(ident,path.name,digest,payload,normalize(payload),title,json.dumps(details,ensure_ascii=False),summary,json.dumps(questions), 'review' if issues else 'high','; '.join(issues)))
        db.commit(); count+=1
        if count%20==0: print('Processed',count,flush=True)
    if os.environ.get('ENRICH_WITH_LLM','true').lower()=='true' and os.environ.get('LLM_BASE_URL') and os.environ.get('LLM_MODEL'):
        from ingest.enrich import run
        print(f'LLM enriched {run(DATA)} records')
    for (payload,) in db.execute("SELECT normalized FROM artifacts WHERE normalized != '' GROUP BY normalized HAVING count(*) > 1"):
        db.execute("UPDATE artifacts SET confidence='review', issue=issue || '; Duplicate QR payload' WHERE normalized=?",(payload,))
    db.commit()
    records=db.execute('SELECT id,title,details,summary,confidence,issue FROM artifacts ORDER BY id').fetchall()
    cards=[]
    for ident,title,details,summary,confidence,issue in records:
        safe=html.escape
        cards.append(f'<article><h2>{safe(title)} <small>{safe(ident)} — {safe(confidence)}</small></h2><img src="images/{safe(ident)}.webp" alt="artifact"><img class="qr" src="qrs/{safe(ident)}.png" alt="QR"><p>{safe(summary)}</p><pre>{safe(json.dumps(json.loads(details),indent=2,ensure_ascii=False))}</pre><p>{safe(issue)}</p></article>')
    (DATA/'ingest_report.html').write_text('<!doctype html><meta charset="utf-8"><title>Ingest review</title><style>body{font:16px system-ui;background:#f6f3ec;margin:3rem}article{background:white;padding:1rem;margin:1rem 0;border:1px solid #ddd}img{max-width:220px;max-height:220px;object-fit:contain}.qr{width:120px}small{font-size:.6em}pre{white-space:pre-wrap}</style><h1>Ingest review</h1>'+''.join(cards),encoding='utf8')
    print(f'Processed {count} changed PDFs; {len(records)} records; {sum(r[4]!="high" for r in records)} flagged. Report: data/ingest_report.html')
    if os.environ.get('ENABLE_LOCAL_MODELS','false').lower()=='true':
        from ingest.vectorize import build
        build(DATA)

if __name__=='__main__': main()
