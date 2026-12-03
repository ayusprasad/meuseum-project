"""Inspect each source PDF before ingestion, including image and QR geometry."""
import json, os
from pathlib import Path
import fitz
import zxingcpp
from PIL import Image
from io import BytesIO

root = Path(os.environ['DATASET_DIR'])
results = []
for path in sorted(root.glob('*.pdf')):
    doc = fitz.open(path)
    pages = []
    for i, page in enumerate(doc):
        images = []
        for info in page.get_image_info(xrefs=True):
            images.append({'bbox': [round(x, 1) for x in info['bbox']], 'width': info['width'], 'height': info['height'], 'xref': info['xref']})
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        img = Image.open(BytesIO(pix.tobytes('png')))
        codes = [{'payload': x.text, 'position': str(x.position)} for x in zxingcpp.read_barcodes(img)]
        text = page.get_text('text')
        pages.append({'page': i+1, 'characters':len(text), 'text_preview':text[:350], 'images':images, 'qr':codes})
    results.append({'file':path.name, 'pages':pages})
Path('docs/dataset_inspection.json').write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding='utf8')
print('Inspected', len(results), 'PDFs;', sum(len(x['pages']) for x in results), 'pages;', sum(len(p['qr']) for x in results for p in x['pages']), 'QR codes')
