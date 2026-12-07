import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';

type UploadResult = { filename: string; status: 'added' | 'duplicate' | 'rejected'; artifact_id: string | null; reason: string | null; pdf_url?: string };

export default function AddDocumentPage() {
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [error, setError] = useState('');

  function choose(list: FileList | null) {
    if (!list) return;
    setFiles(Array.from(list).slice(0, 10));
    setResults([]);
    setError('');
  }

  function submit() {
    if (!files.length || busy) return;
    setBusy(true);
    setProgress(0);
    setError('');
    const form = new FormData();
    files.forEach(file => form.append('files', file, file.name));
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/upload');
    xhr.upload.onprogress = event => {
      if (event.lengthComputable) setProgress(Math.round(event.loaded * 100 / event.total));
    };
    xhr.onload = () => {
      setBusy(false);
      try {
        const body = JSON.parse(xhr.responseText);
        if (xhr.status < 200 || xhr.status >= 300) throw new Error(body.message || 'Upload failed');
        setResults(body.results || []);
        setProgress(100);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : 'Upload failed');
      }
    };
    xhr.onerror = () => { setBusy(false); setError('The guide server could not be reached.'); };
    xhr.send(form);
  }

  return <div className="add-document-page">
    <Link to="/" className="back">← Back to scanner</Link>
    <span className="eyebrow small">GROW THE COLLECTION</span>
    <h1>Add a document</h1>
    <p>Choose museum object PDFs. Each accepted document receives its own artifact card and QR code.</p>
    <div className={'document-drop' + (dragging ? ' dragging' : '')}
      onDragOver={event => { event.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={event => { event.preventDefault(); setDragging(false); choose(event.dataTransfer.files); }}>
      <label htmlFor="document-files">Select PDF files</label>
      <input ref={input} id="document-files" type="file" accept=".pdf,application/pdf" multiple
        onChange={event => choose(event.target.files)} />
      <p>or drag up to 10 PDFs here (25 MB per file)</p>
    </div>
    {files.length > 0 && <div aria-live="polite"><p>{files.length} selected: {files.map(f => f.name).join(', ')}</p>
      <button type="button" className="document-submit" onClick={submit} disabled={busy}>{busy ? 'Adding…' : 'Add documents'}</button></div>}
    {busy && <div role="status"><progress max="100" value={progress} aria-label="Upload progress" /> {progress}% uploaded; indexing may take a little longer.</div>}
    {error && <p role="alert" className="document-error">{error}</p>}
    {results.length > 0 && <section aria-label="Upload results" aria-live="polite" className="document-results">
      <h2>Results</h2>
      {results.map((result, index) => <article key={index}>
        <strong>{result.filename}</strong><span className="document-status">{result.status}</span>
        {result.reason && <p>{result.reason}</p>}
        {result.artifact_id && <div className="document-actions">
          <Link to={'/artifact/' + encodeURIComponent(result.artifact_id)}>Open artifact</Link>
          {result.pdf_url && <a href={result.pdf_url} download>Download QR-stamped PDF</a>}
          <Link to={'/artifact/' + encodeURIComponent(result.artifact_id) + '#chat'}>Ask the guide</Link>
        </div>}
      </article>)}
    </section>}
  </div>;
}
