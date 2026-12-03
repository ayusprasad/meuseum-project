"""Create a looping Y4M fake camera stream from a real artifact QR crop."""
from pathlib import Path
import sys
import numpy as np
from PIL import Image, ImageOps
ROOT=Path(__file__).resolve().parents[1]
if len(sys.argv)>1 and sys.argv[1]=='--unknown':
    import qrcode
    unknown=ROOT/'data/unknown-qr.png';qrcode.make('unknown-museum-test-payload').save(unknown)
    sys.argv=[sys.argv[0],str(unknown),str(ROOT/'data/unknown-camera.y4m')]
qr=Image.open(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'data/qrs/CMA-101358.png').convert('RGB')
qr=ImageOps.contain(qr,(350,350),Image.Resampling.NEAREST)
canvas=Image.new('RGB',(640,480),'white');canvas.paste(qr,((640-qr.width)//2,(480-qr.height)//2))
rgb=np.asarray(canvas,dtype=np.float32);r,g,b=rgb[:,:,0],rgb[:,:,1],rgb[:,:,2]
y=np.clip(16+.257*r+.504*g+.098*b,0,255).astype('uint8')
u=np.clip(128-.148*r-.291*g+.439*b,0,255).astype('uint8')[::2,::2]
v=np.clip(128+.439*r-.368*g-.071*b,0,255).astype('uint8')[::2,::2]
path=Path(sys.argv[2]) if len(sys.argv)>2 else ROOT/'data/fake-camera.y4m'
with path.open('wb') as f:
    f.write(b'YUV4MPEG2 W640 H480 F10:1 Ip A1:1 C420jpeg\n')
    frame=b'FRAME\n'+y.tobytes()+u.tobytes()+v.tobytes()
    for _ in range(30):f.write(frame)
print(path)
