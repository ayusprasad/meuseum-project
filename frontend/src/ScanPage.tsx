import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

type JsQRType = typeof import('jsqr')['default'];
let jsQRMod: JsQRType | null = null;
async function loadJsQR(): Promise<JsQRType> {
  if (!jsQRMod) {
    jsQRMod = (await import('jsqr')).default;
  }
  return jsQRMod;
}

const MAX_UPLOAD_BYTES = 8 * 1024 * 1024;
const DEBOUNCE_MS = 2500;

export default function ScanPage({ onBackendState }: { onBackendState?: (ok: boolean) => void }) {
  const navigate = useNavigate();
  const video = useRef<HTMLVideoElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const busy = useRef(false);
  const lastScan = useRef<{ payload: string; at: number }>({ payload: '', at: 0 });
  const [status, setStatus] = useState('Starting your camera…');
  const [camera, setCamera] = useState(false);
  const [drag, setDrag] = useState(false);

  async function matched(payload: string) {
    const now = Date.now();
    if (busy.current) return;
    if (lastScan.current.payload === payload && now - lastScan.current.at < DEBOUNCE_MS) return;
    busy.current = true;
    lastScan.current = { payload, at: now };
    setStatus('Finding this object in the collection…');
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 12000);
    try {
      const r = await fetch('/api/match', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ payload }),
        signal: ctrl.signal,
      });
      if (r.status >= 500) onBackendState?.(false);
      else onBackendState?.(true);
      if (!r.ok) {
        let msg = 'This QR code isn’t in the collection. Try another code.';
        try {
          const err = await r.json();
          if (r.status !== 404 && err?.message) msg = err.message;
        } catch {
          // keep default message
        }
        throw Error(msg);
      }
      const x = await r.json();
      sessionStorage.removeItem('museum-chat-' + x.artifact_id);
      navigate('/artifact/' + encodeURIComponent(x.artifact_id));
    } catch (e) {
      if (e instanceof TypeError || (e instanceof DOMException && e.name === 'AbortError')) {
        onBackendState?.(false);
        setStatus('Could not connect to the guide. Retrying shortly or try again.');
      } else {
        setStatus(e instanceof Error ? e.message : 'Could not connect to the guide.');
      }
      window.setTimeout(() => {
        busy.current = false;
      }, 1500);
    } finally {
      window.clearTimeout(tid);
    }
  }

  async function decodeFile(file: File) {
    const mime = (file.type || '').toLowerCase();
    if (mime === 'image/svg+xml' || mime === 'application/pdf' || !mime.startsWith('image/')) {
      setStatus('Please choose a raster image (PNG, JPEG, or WebP). SVG and PDF are not supported.');
      return;
    }
    if (file.size <= 0) {
      setStatus('That file is empty. Please choose a valid QR image.');
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setStatus('Image must be 8 MB or smaller.');
      return;
    }
    setStatus('Reading your image…');
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 15000);
    try {
      const bitmap = await createImageBitmap(file);
      const c = document.createElement('canvas');
      c.width = bitmap.width;
      c.height = bitmap.height;
      const ctx = c.getContext('2d');
      if (!ctx) throw Error('Could not read that image.');
      ctx.drawImage(bitmap, 0, 0);
      bitmap.close();
      const pixels = ctx.getImageData(0, 0, c.width, c.height);
      const jsQR = await loadJsQR();
      const decoded = jsQR(pixels.data, c.width, c.height, { inversionAttempts: 'attemptBoth' });
      if (decoded) {
        await matched(decoded.data);
        return;
      }
      const data = new FormData();
      data.append('file', file);
      const r = await fetch('/api/decode-qr', { method: 'POST', body: data, signal: ctrl.signal });
      if (r.status >= 500) onBackendState?.(false);
      else onBackendState?.(true);
      if (!r.ok) throw Error('We couldn’t find a QR code in that image. Try a clearer picture.');
      await matched((await r.json()).payload);
    } catch (e) {
      if (e instanceof TypeError || (e instanceof DOMException && e.name === 'AbortError')) {
        onBackendState?.(false);
        setStatus('Could not connect to the guide while reading that image.');
      } else {
        setStatus(e instanceof Error ? e.message : 'Could not read that image.');
      }
    } finally {
      window.clearTimeout(tid);
    }
  }

  useEffect(() => {
    let stream: MediaStream | undefined;
    let frame = 0;
    let active = true;

    const stopStream = () => {
      cancelAnimationFrame(frame);
      frame = 0;
      stream?.getTracks().forEach((t) => {
        t.onended = null;
        t.stop();
      });
      stream = undefined;
      if (video.current) video.current.srcObject = null;
      setCamera(false);
    };

    const tick = () => {
      if (!active || document.hidden) return;
      const v = video.current;
      if (v && v.readyState >= 2 && !busy.current && v.videoWidth && v.videoHeight) {
        const c = document.createElement('canvas');
        c.width = v.videoWidth;
        c.height = v.videoHeight;
        const ctx = c.getContext('2d');
        if (ctx && jsQRMod) {
          ctx.drawImage(v, 0, 0);
          const image = ctx.getImageData(0, 0, c.width, c.height);
          const qr = jsQRMod(image.data, c.width, c.height, { inversionAttempts: 'dontInvert' });
          if (qr) void matched(qr.data);
        }
      }
      frame = requestAnimationFrame(tick);
    };

    const startCamera = () => {
      if (!active || document.hidden || stream) return;
      if (!navigator.mediaDevices?.getUserMedia) {
        setStatus('Camera unavailable. Upload or paste a QR image instead.');
        return;
      }
      navigator.mediaDevices
        .getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false })
        .then((s) => {
          if (!active || document.hidden) {
            s.getTracks().forEach((t) => t.stop());
            return;
          }
          stream = s;
          void loadJsQR().catch(() => {});
          s.getVideoTracks?.().forEach((t) => {
            t.onended = () => {
              if (!active) return;
              stopStream();
              setStatus('Camera unavailable. Upload or paste a QR image instead.');
            };
          });
          if (video.current) {
            video.current.srcObject = s;
            void video.current.play().catch(() => {});
          }
          setCamera(true);
          setStatus('Point your camera at an artifact’s QR code.');
          frame = requestAnimationFrame(tick);
        })
        .catch((err) => {
          if (!active) return;
          const name = err instanceof DOMException ? err.name : '';
          if (name === 'NotReadableError' || name === 'AbortError') {
            setStatus('Camera unavailable (in use by another tab or app). Upload or paste a QR image instead.');
          } else {
            setStatus('Camera unavailable. Upload or paste a QR image instead.');
          }
        });
    };

    const onVisibility = () => {
      if (document.hidden) {
        stopStream();
      } else if (active) {
        startCamera();
      }
    };

    const paste = (e: ClipboardEvent) => {
      const image = Array.from(e.clipboardData?.files || []).find((f) => f.type.startsWith('image/'));
      if (image) void decodeFile(image);
    };

    startCamera();
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('paste', paste);

    return () => {
      active = false;
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('paste', paste);
      stopStream();
    };
  }, []);

  return (
    <div className="scan-layout">
      <section className="intro">
        <div className="eyebrow">
          <span /> YOUR PERSONAL MUSEUM COMPANION
        </div>
        <h1>
          Every object
          <br />
          <em>has a story.</em>
        </h1>
        <p>Look closer, discover more. Scan the QR code beside an artifact to uncover its story and ask your own questions.</p>
        <div className="steps">
          <div>
            <b>01</b>
            <span>Find a QR code</span>
          </div>
          <div>
            <b>02</b>
            <span>Scan to explore</span>
          </div>
          <div>
            <b>03</b>
            <span>Follow your curiosity</span>
          </div>
        </div>
      </section>
      <section
        className="scan-card"
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          if (e.dataTransfer.files[0]) void decodeFile(e.dataTransfer.files[0]);
        }}
      >
        <div className="card-heading">
          <div>
            <span className="eyebrow small">START EXPLORING</span>
            <h2>Scan an artifact</h2>
          </div>
          <span className="scan-symbol" aria-hidden="true">⌗</span>
        </div>
        <div className={'viewfinder ' + (drag ? 'drag' : '')}>
          <video ref={video} muted playsInline aria-label="Camera preview" />
          <div className="corners" aria-hidden="true">
            <i />
            <i />
            <i />
            <i />
          </div>
          {!camera && (
            <div className="camera-placeholder">
              <span aria-hidden="true">▧</span>
              <p>Camera preview</p>
            </div>
          )}
          <div className="scan-line" aria-hidden="true" />
        </div>
        <p className="scan-status" role="status">
          <span className={'status-dot ' + (camera ? 'on' : '')} />
          {status}
        </p>
        <button type="button" className="button dark" onClick={() => fileRef.current?.click()}>
          <span aria-hidden="true">↥</span> Upload a QR image
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif,image/bmp"
          hidden
          onChange={(e) => {
            if (e.target.files?.[0]) void decodeFile(e.target.files[0]);
            e.target.value = '';
          }}
        />
        <p className="upload-hint">or drag and drop an image · paste with Ctrl+V</p>
      </section>
      <div className="scan-bottom">
        <span>AN OPEN INVITATION TO DISCOVER</span>
        <span>TAKE YOUR TIME ↗</span>
      </div>
    </div>
  );
}
