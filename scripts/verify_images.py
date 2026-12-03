"""Compare each generated artwork thumbnail with its PDF's sole first-page image."""
import io, os, sqlite3, sys
from pathlib import Path
import pymupdf
from PIL import Image, ImageChops, ImageStat
project=Path(__file__).resolve().parents[1];sys.path.insert(0,str(project))
from backend.app import config  # Loads DATASET_DIR from .env when necessary.
root=Path(os.environ['DATASET_DIR']); data=project/'data'
db=sqlite3.connect(data/'museum.db');failed=[];total=0
for ident,pdf in db.execute('SELECT id,pdf FROM artifacts'):
    doc=pymupdf.open(root/pdf); info=doc[0].get_image_info(xrefs=True)
    if len(info)!=1 or not info[0]['xref']: failed.append((ident,'image ambiguity'));continue
    expected=Image.open(io.BytesIO(doc.extract_image(info[0]['xref'])['image'])).convert('RGB').resize((64,64))
    actual=Image.open(data/'images'/f'{ident}.webp').convert('RGB').resize((64,64))
    difference=sum(ImageStat.Stat(ImageChops.difference(expected,actual)).mean)/3
    if difference>5: failed.append((ident,round(difference,2)))
    total+=1
print(f'{total-len(failed)}/{total} generated artwork images match their PDF image; failures: {failed}')
if failed: raise SystemExit(1)
