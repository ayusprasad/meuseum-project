import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiFetch } from './auth';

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
  const pasteInputRef = useRef<HTMLInputElement>(null);
  const busy = useRef(false);
  const lastScan = useRef<{ payload: string; at: number }>({ payload: '', at: 0 });
  const streamRef = useRef<MediaStream | null>(null);
  const frameRef = useRef(0);
  const attemptRef = useRef(0);
  const startingRef = useRef(false);
  const mountedRef = useRef(false);
  const pollTimerRef = useRef<number | null>(null);
  const [status, setStatus] = useState('Camera is off. Choose Scan QR code when you are ready.');
  const [camera, setCamera] = useState(false);
  const [starting, setStarting] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [resumeRequired, setResumeRequired] = useState(false);
  const [drag, setDrag] = useState(false);
  const [qrText, setQrText] = useState('');

  function stopCamera(updateUi = true, nextStatus?: string) {
    attemptRef.current += 1;
    startingRef.current = false;
    cancelAnimationFrame(frameRef.current);
    frameRef.current = 0;
    const stream = streamRef.current;
    streamRef.current = null;
    stream?.getTracks().forEach((track) => {
      track.onended = null;
      track.stop();
    });
    if (video.current) video.current.srcObject = null;
    if (updateUi) {
      setCamera(false);
      setStarting(false);
      if (nextStatus !== undefined) setStatus(nextStatus);
    }
  }

  function cameraErrorMessage(error: unknown) {
    if (error instanceof Error && error.message === 'scanner_chunk_failed') {
      return 'Could not load the QR scanner module. Check your connection and try again, or upload or paste a QR image or text below.';
    }
    const name = error instanceof DOMException ? error.name : '';
    if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
      return 'Camera permission was denied. Re-enable camera access in this site’s browser settings and try again, or upload or paste a QR image below.';
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      return 'No camera was found on this device. Connect or enable a camera and try again, or upload or paste a QR image below.';
    }
    if (name === 'NotReadableError') {
      return 'The camera is in use by another app or tab. Close it and try again, or upload or paste a QR image below.';
    }
    if (name === 'SecurityError') {
      return 'Camera access was blocked by browser security settings. Allow camera permissions or open the HTTPS address, or upload or paste a QR image below.';
    }
    return 'We couldn’t start the camera. Check your browser and try again, or upload or paste a QR image below.';
  }

  async function startCamera() {
    if (startingRef.current) return;
    if (streamRef.current) stopCamera(false);
    startingRef.current = true;
    const attempt = ++attemptRef.current;
    setStarting(true);
    setCameraError('');
    setResumeRequired(false);
    setStatus('Requesting camera access…');
    if (!window.isSecureContext && !['localhost', '127.0.0.1', '::1', '[::1]'].includes(window.location.hostname)) {
      setCameraError('Camera access requires localhost or HTTPS (browsers block the camera on plain http:// LAN URLs). Open the HTTPS address from scripts\\serve_lan.ps1, or upload or paste a QR image below.');
      setStarting(false);
      startingRef.current = false;
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      setCameraError('Camera access is not supported in this browser. Upload or paste a QR image or text instead.');
      setStarting(false);
      startingRef.current = false;
      return;
    }

    let stream: MediaStream | null = null;
    try {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
      } catch (error) {
        const name = error instanceof DOMException ? error.name : '';
        if (name !== 'OverconstrainedError' && name !== 'ConstraintNotSatisfiedError') throw error;
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      }
      if (!mountedRef.current || attempt !== attemptRef.current || document.hidden) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      stream.getVideoTracks().forEach((track) => {
        track.onended = () => {
          if (streamRef.current !== stream) return;
          stopCamera();
          setCameraError('The camera stopped unexpectedly. Check the device and try again.');
        };
      });
      try {
        await loadJsQR();
      } catch {
        throw new Error('scanner_chunk_failed');
      }
      if (!mountedRef.current || attempt !== attemptRef.current || document.hidden) {
        stopCamera(false);
        return;
      }
      if (!video.current) throw new Error('Camera preview is unavailable.');
      video.current.srcObject = stream;
      await video.current.play();
      if (!mountedRef.current || attempt !== attemptRef.current || document.hidden) {
        stopCamera(false);
        return;
      }
      setCamera(true);
      setStatus('Point your camera at an artifact’s QR code.');

      const tick = () => {
        if (!mountedRef.current || attempt !== attemptRef.current || document.hidden || streamRef.current !== stream) return;
        const element = video.current;
        if (element && element.readyState >= 2 && !busy.current && element.videoWidth > 0 && element.videoHeight > 0) {
          const canvas = document.createElement('canvas');
          canvas.width = element.videoWidth;
          canvas.height = element.videoHeight;
          const context = canvas.getContext('2d');
          if (context && jsQRMod) {
            try {
              context.drawImage(element, 0, 0, canvas.width, canvas.height);
              const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
              const qr = jsQRMod(pixels.data, canvas.width, canvas.height, { inversionAttempts: 'dontInvert' });
              if (qr) {
                stopCamera();
                void matched(qr.data, 'camera');
                return;
              }
            } catch {
              // Ignore transient frame read errors while video stream stabilizes
            }
          }
        }
        frameRef.current = requestAnimationFrame(tick);
      };
      frameRef.current = requestAnimationFrame(tick);
    } catch (error) {
      stream?.getTracks().forEach((track) => track.stop());
      if (attempt !== attemptRef.current || !mountedRef.current) return;
      stopCamera();
      setCameraError(cameraErrorMessage(error));
      setStatus('');
    } finally {
      if (attempt === attemptRef.current) {
        startingRef.current = false;
        setStarting(false);
      }
    }
  }

  async function matched(payload: string, source: 'camera' | 'upload' | 'paste', retryAttempt = 0) {
    stopCamera();
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    const cleaned = payload.trim();
    if (!cleaned) {
      setStatus('Enter or paste a QR URL or artifact ID.');
      return;
    }
    const now = Date.now();
    if (retryAttempt === 0 && busy.current) return;
    if (retryAttempt === 0 && lastScan.current.payload === cleaned && now - lastScan.current.at < DEBOUNCE_MS) return;
    busy.current = true;
    lastScan.current = { payload: cleaned, at: now };
    setStatus(retryAttempt > 0 ? 'This artifact is still being prepared. Checking again…' : 'Finding this object in the collection…');
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 12000);
    try {
      const r = await apiFetch('/api/match', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ payload: cleaned, source }),
        signal: ctrl.signal,
      });
      if (r.status >= 500) onBackendState?.(false);
      else onBackendState?.(true);
      if (!r.ok) {
        let msg = 'This QR code isn’t in the collection. Try another code.';
        try {
          const err = await r.json();
          if (r.status === 409 && String(err?.message || '').toLowerCase().includes('still being prepared') && retryAttempt < 15) {
            pollTimerRef.current = window.setTimeout(() => {
              if (mountedRef.current) void matched(cleaned, source, retryAttempt + 1);
            }, 1000);
            return;
          }
          if (r.status === 404 && String(err?.message || '').toLowerCase().includes('not currently available')) {
            msg = 'This artifact is not currently available. It may have been unpublished by museum staff.';
          } else if (r.status !== 404 && err?.message) {
            msg = err.message;
          }
        } catch {
          // keep default message
        }
        throw Error(msg);
      }
      const x = await r.json();
      busy.current = false;
      sessionStorage.removeItem('museum-chat-' + x.artifact_id);
      navigate('/artifact/' + encodeURIComponent(x.artifact_id), { state: { fromScan: true } });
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

  async function decodeFile(file: File, source: 'upload' | 'paste' = 'upload') {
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
        await matched(decoded.data, source);
        return;
      }
      const data = new FormData();
      data.append('file', file);
      const r = await apiFetch('/api/decode-qr', { method: 'POST', body: data, signal: ctrl.signal });
      if (r.status >= 500) onBackendState?.(false);
      else onBackendState?.(true);
      if (!r.ok) throw Error('We couldn’t find a QR code in that image. Try a clearer picture.');
      await matched((await r.json()).payload, source);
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
    mountedRef.current = true;
    const onVisibility = () => {
      if (!document.hidden || (!streamRef.current && !startingRef.current)) return;
      stopCamera();
      setResumeRequired(true);
      setStatus('Camera paused while this tab was hidden. Tap to resume scanning.');
    };
    const onPageHide = () => {
      if (!streamRef.current && !startingRef.current) return;
      stopCamera();
      setResumeRequired(true);
      setStatus('Camera paused. Tap to resume scanning.');
    };
    const paste = (e: ClipboardEvent) => {
      const image = Array.from(e.clipboardData?.files || []).find((f) => f.type.startsWith('image/'));
      if (image) {
        void decodeFile(image, 'paste');
        return;
      }
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea') return;
      const text = e.clipboardData?.getData('text')?.trim();
      if (text) void matched(text, 'paste');
    };

    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('paste', paste);
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('beforeunload', onPageHide);

    return () => {
      mountedRef.current = false;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('paste', paste);
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('beforeunload', onPageHide);
      stopCamera(false);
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
        <p>Look closer, discover more. Tap Scan QR code to open the camera, or upload or paste a QR image to uncover an artifact’s story.</p>
        <Link className="document-download" to="/collection">Browse the collection</Link>
        <br />
        <Link className="document-download" to="/add-document">Upload a PDF and ask</Link>
        <div className="steps">
          <div>
            <b>01</b>
            <span>Find a QR code</span>
          </div>
          <div>
            <b>02</b>
            <span>Tap Scan QR code</span>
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
          <video id="camera-preview" ref={video} autoPlay muted playsInline aria-label="Camera preview" />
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
        <p className="scan-status" role={cameraError ? 'alert' : 'status'} aria-live="polite">
          <span className={'status-dot ' + (camera ? 'on' : '')} />
          {cameraError || status}
        </p>
        {cameraError && (
          <div className="scan-fallbacks" aria-label="Alternative ways to scan">
            <button type="button" onClick={() => fileRef.current?.click()}>
              Upload photo of QR
            </button>
            <button type="button" onClick={() => pasteInputRef.current?.focus()}>
              Paste QR text
            </button>
          </div>
        )}
        <button
          type="button"
          className="button dark camera-action"
          aria-label={camera ? 'Stop scanning' : cameraError ? 'Try again' : resumeRequired ? 'Tap to resume scanning' : 'Scan QR code'}
          aria-controls="camera-preview"
          disabled={starting}
          onClick={() => {
            if (camera) {
              stopCamera(true, 'Scanning stopped. Tap to resume scanning.');
              setResumeRequired(true);
            } else {
              void startCamera();
            }
          }}
        >
          {camera ? (
            <><span aria-hidden="true">■</span> Stop scanning</>
          ) : starting ? (
            <>Starting camera…</>
          ) : cameraError ? (
            <>Try again</>
          ) : resumeRequired ? (
            <><CameraIcon /> Tap to resume scanning</>
          ) : (
            <><CameraIcon /> Scan QR code</>
          )}
        </button>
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
        <form
          className="scan-paste"
          onSubmit={(e) => {
            e.preventDefault();
            if (qrText.trim()) void matched(qrText, 'paste');
          }}
        >
          <label htmlFor="qr-text-input">Or paste a QR link or artifact ID</label>
          <div className="scan-paste-row">
            <input
              id="qr-text-input"
              ref={pasteInputRef}
              value={qrText}
              onChange={(e) => setQrText(e.target.value)}
              placeholder="e.g. CMA-101358 or https://…/artifact/UPL-000009"
            />
            <button type="submit">Open</button>
          </div>
        </form>
      </section>
      <div className="scan-bottom">
        <span>AN OPEN INVITATION TO DISCOVER</span>
        <span>TAKE YOUR TIME ↗</span>
      </div>
    </div>
  );
}

function CameraIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4 7h3l1.5-2h7L17 7h3v12H4z" />
      <circle cx="12" cy="13" r="4" />
    </svg>
  );
}
