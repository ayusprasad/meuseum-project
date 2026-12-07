import hashlib, html, json, os, re, sqlite3, sys
from pathlib import Path
from io import BytesIO
import pymupdf as fitz
from PIL import Image
from backend.app import config  # Loads the optional project .env before reading settings.
from backend.app.qr.util import decode_image, normalize
from .document import parse_profile, page_chunks
from backend.app.db.catalog import ARTIFACT_COLUMNS, ensure_footprint, migrate_catalog
from .runtime import folders, writer_lock

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
def _run():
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
    migrate_catalog(db)
    count=0
    for path in sorted(source.glob('*.pdf')):
        ident=path.stem.split('_')[0]
        existing=db.execute('SELECT source FROM artifacts WHERE id=?',(ident,)).fetchone()
        if ident.startswith('UPL-') or (existing and existing[0]=='uploaded'):
            continue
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
        for chunk in page_chunks((page.get_text('text') for page in list(doc)[:-1]), ident):
            db.execute('INSERT INTO chunks VALUES (?,?,?,?)',tuple(chunk[k] for k in ('artifact_id','page','section','text')))
        values=(ident,path.name,digest,payload,normalize(payload),title,json.dumps(details,ensure_ascii=False),summary,json.dumps(questions), 'review' if issues else 'high','; '.join(issues))
        db.execute(f'INSERT INTO artifacts ({ARTIFACT_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '+','.join(f'{key}=excluded.{key}' for key in ARTIFACT_COLUMNS.split(',')[1:])+" WHERE artifacts.source='original'",values)
        db.commit(); count+=1
        if count%20==0: print('Processed',count,flush=True)
    if os.environ.get('ENRICH_WITH_LLM','true').lower()=='true' and os.environ.get('LLM_BASE_URL') and os.environ.get('LLM_MODEL'):
        from ingest.enrich import run
        print(f'LLM enriched {run(DATA)} records')
    for (payload,) in db.execute("SELECT normalized FROM artifacts WHERE normalized != '' GROUP BY normalized HAVING count(*) > 1"):
        db.execute("UPDATE artifacts SET confidence='review', issue=issue || '; Duplicate QR payload' WHERE normalized=? AND source='original'",(payload,))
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
    ensure_footprint(db, DATA, config.UPLOAD_DIR)
    db.close()


def main():
    with writer_lock(folders(DATA)):
        _run()

if __name__=='__main__': main()
