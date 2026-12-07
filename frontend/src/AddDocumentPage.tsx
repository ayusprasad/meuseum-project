import { useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import type { Message, Pipeline, Scores } from './ArtifactPage';
import { readEvents } from './readEvents';

type UploadResult = { filename: string; status: 'added' | 'duplicate' | 'rejected'; artifact_id: string | null; reason: string | null; pdf_url?: string; publication?: string };

export default function AddDocumentPage() {
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [results, setResults] = useState<UploadResult[]>([]);
  const [error, setError] = useState('');
  const [question, setQuestion] = useState('');
  const [status, setStatus] = useState('');
  const [answer, setAnswer] = useState('');

  function choose(list: FileList | null) {
    if (!list) return;
    setFiles(Array.from(list).slice(0, 10));
    setResults([]);
    setError('');
  }

  async function submit() {
    if (!files.length || busy) return;
    if (question.trim() && files.length !== 1) { setError('Choose one PDF when asking a question.'); return; }
    setBusy(true);
    setProgress(0);
    setError('');
    setAnswer('');
    if (question.trim()) {
      const form = new FormData();
      form.append('file', files[0]);
      form.append('question', question.trim());
      let result: UploadResult | undefined;
      let text = '';
      let pipeline: Pipeline | undefined;
      let scores: Scores | undefined;
      let pages: number[] = [];
      let failed = false;
      let completed = false;
      try {
        const response = await fetch('/api/upload-and-ask', { method: 'POST', body: form });
        await readEvents(response, (kind, value) => {
          if (kind === 'status') {
            const labels: Record<string, string> = { validating: 'Validating PDF…', checking_duplicates: 'Checking for duplicates…', indexing: 'Indexing the document…', ready: 'Ready for every visitor', duplicate: 'Opening the existing artifact…', pending_approval: 'Awaiting museum approval' };
            if (value.phase) setStatus(labels[value.phase] || value.phase);
            if (value.status) { result = value; setResults([value]); }
          } else if (kind === 'token') { text += value; setAnswer(text); }
          else if (kind === 'sources') pages = value;
          else if (kind === 'done') { pipeline = value.pipeline; completed = true; }
          else if (kind === 'scores') scores = value;
          else if (kind === 'error') { failed = true; setError(value.message || 'The answer could not be prepared.'); }
        });
        if (result?.artifact_id && completed && text && !failed) {
          const conversation: Message[] = [{ role: 'user', text: question.trim() }, { role: 'assistant', text, pages, pipeline, scores, complete: true, checking: false }];
          navigate('/artifact/' + encodeURIComponent(result.artifact_id), { state: { uploadConversation: conversation } });
        }
      } catch (cause) { setError(cause instanceof Error ? cause.message : 'Upload failed.'); }
      finally { setBusy(false); }
      return;
    }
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
        const existing = body.results?.[0];
        if (body.results?.length === 1 && existing.status === 'duplicate' && existing.artifact_id && existing.publication !== 'pending' && existing.publication !== 'unpublished') {
          navigate('/artifact/' + encodeURIComponent(existing.artifact_id));
        }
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
        disabled={busy} onChange={event => choose(event.target.files)} />
      <p>or drag up to 10 PDFs here (25 MB per file)</p>
    </div>
    <label className="upload-question-label" htmlFor="upload-question">Ask about this PDF (optional)</label>
    <textarea id="upload-question" value={question} maxLength={2000} disabled={busy} onChange={event => setQuestion(event.target.value)} placeholder="What would you like to know about the object?" />
    {files.length > 0 && <div aria-live="polite"><p>{files.length} selected: {files.map(f => f.name).join(', ')}</p>
      <button type="button" className="document-submit" onClick={() => void submit()} disabled={busy}>{busy ? 'Adding…' : question.trim() ? 'Upload and ask' : 'Add documents'}</button></div>}
    {busy && <div role="status">{question.trim() ? status || 'Uploading PDF…' : <><progress max="100" value={progress} aria-label="Upload progress" /> {progress}% uploaded; indexing may take a little longer.</>}</div>}
    {answer && <p aria-live="polite" className="upload-answer">{answer}</p>}
    {error && <p role="alert" className="document-error">{error}</p>}
    {results.length > 0 && <section aria-label="Upload results" aria-live="polite" className="document-results">
      <h2>Results</h2>
      {results.map((result, index) => <article key={index}>
        <strong>{result.filename}</strong><span className="document-status">{result.status}</span>
        {result.reason && <p>{result.reason}</p>}
        {result.publication === 'pending' && <p>Awaiting museum approval before this artifact becomes public.</p>}
        {result.artifact_id && result.publication !== 'pending' && result.publication !== 'unpublished' && <div className="document-actions">
          <Link to={'/artifact/' + encodeURIComponent(result.artifact_id)}>Open artifact</Link>
          {result.pdf_url && <a href={result.pdf_url} download>Download QR-stamped PDF</a>}
          <Link to={'/artifact/' + encodeURIComponent(result.artifact_id) + '#chat'}>Ask the guide</Link>
        </div>}
      </article>)}
    </section>}
  </div>;
}
