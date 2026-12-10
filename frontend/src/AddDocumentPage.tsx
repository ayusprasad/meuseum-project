import { useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import type { Message, Pipeline, Scores } from './ArtifactPage';
import { readEvents } from './readEvents';
import { apiFetch, useAuth } from './auth';
import './staff.css';

type UploadResult = { filename: string; status: 'added' | 'duplicate' | 'rejected'; outcome?: string; artifact_id: string | null; reason: string | null; pdf_url?: string; publication?: string; duration_ms?: number; steps?: { name: string; duration_ms: number }[] };
type FileProgress = { filename: string; state: 'queued' | 'processing' | 'completed' | 'failed'; phase?: string; result?: UploadResult };

const phaseLabels: Record<string, string> = { validating: 'Validating PDF…', checking_duplicates: 'Checking for duplicates…', registering: 'Creating artifact and QR…', indexing: 'Indexing the document…', persisting: 'Saving the document…', ready: 'Ready for every visitor', duplicate: 'Opening the existing artifact…', pending_approval: 'Awaiting museum approval' };

export default function AddDocumentPage() {
  const { identity, loading, refresh } = useAuth();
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
  const [fileProgress, setFileProgress] = useState<FileProgress[]>([]);

  function choose(list: FileList | null) {
    if (!list) return;
    const selected = Array.from(list).slice(0, 10);
    setFiles(selected);
    setFileProgress(selected.map(file => ({ filename: file.name, state: 'queued' })));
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
    setStatus('');
    setResults([]);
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
        const response = await apiFetch('/api/upload-and-ask', { method: 'POST', body: form });
        if (response.status === 401) { await refresh(); return; }
        await readEvents(response, (kind, value) => {
          if (kind === 'status') {
            if (value.phase) setStatus(phaseLabels[value.phase] || value.phase);
            setFileProgress(current => current.map((file, index) => index === 0
              ? { ...file, state: value.status === 'rejected' ? 'failed' : 'processing', phase: phaseLabels[value.phase] || value.phase }
              : file));
            if (value.status) {
              result = value;
              setResults([value]);
              setFileProgress(current => current.map((file, index) => index === 0
                ? { ...file, state: value.status === 'rejected' ? 'failed' : 'completed', result: value }
                : file));
            }
          } else if (kind === 'token') { text += value; setAnswer(text); }
          else if (kind === 'sources') pages = value;
          else if (kind === 'done') { pipeline = value.pipeline; completed = true; }
          else if (kind === 'scores') scores = value;
          else if (kind === 'error') {
            failed = true;
            setFileProgress(current => current.map((file, index) => index === 0 ? { ...file, state: 'failed' } : file));
            setError(value.message || 'The answer could not be prepared.');
          }
        });
        if (result?.artifact_id && completed && text && !failed) {
          const conversation: Message[] = [{ role: 'user', text: question.trim() }, { role: 'assistant', text, pages, pipeline, scores, complete: true, checking: false }];
          navigate('/artifact/' + encodeURIComponent(result.artifact_id), { state: { uploadConversation: conversation } });
        }
      } catch (cause) {
        setFileProgress(current => current.map((file, index) => index === 0 && file.state !== 'completed' ? { ...file, state: 'failed' } : file));
        setError(cause instanceof Error ? cause.message : 'Upload failed.');
      }
      finally { setBusy(false); }
      return;
    }
    const form = new FormData();
    files.forEach(file => form.append('files', file, file.name));
    try {
      const response = await apiFetch('/api/upload-events', { method: 'POST', body: form });
      if (response.status === 401) { await refresh(); return; }
      const completed: UploadResult[] = [];
      await readEvents(response, (kind, value) => {
        if (kind === 'status' && value.phase) {
          const phase = phaseLabels[value.phase] || value.phase;
          setStatus(`${value.filename || 'Document'}: ${phase}`);
          setFileProgress(current => current.map((file, index) => index === Number(value.index)
            ? { ...file, state: 'processing', phase }
            : file));
        }
        if (kind === 'report') {
          const result = value as UploadResult;
          completed.push(result);
          setResults([...completed]);
          setProgress(Math.round(completed.length * 100 / files.length));
          setFileProgress(current => current.map((file, index) => index === Number(value.index)
            ? { ...file, state: result.status === 'rejected' ? 'failed' : 'completed', result }
            : file));
        }
      });
    } catch (cause) {
      setFileProgress(current => current.map(file => file.state === 'processing' ? { ...file, state: 'failed' } : file));
      setError(cause instanceof Error ? cause.message : 'Upload failed');
    }
    finally { setBusy(false); }
  }

  if (loading) return <div className="skeleton" role="status">Checking access…</div>;
  if (identity?.role === 'AUDIENCE' || !identity) return <div className="access-page"><h1>Staff access</h1><p>Sign in as a curator or manager to add documents.</p><Link to="/login">Sign in</Link></div>;
  return <section className="add-document-page">
    <Link to="/" className="back">← Back to scanner</Link>
    <header className="staff-page-heading">
      <span className="eyebrow small">GROW THE COLLECTION</span>
      <h1>Add a document</h1>
      <p>Choose museum object PDFs. Each accepted document receives its own artifact card and QR code.</p>
    </header>
    <div className={'document-drop' + (dragging ? ' dragging' : '')}
      onDragOver={event => { event.preventDefault(); setDragging(true); }}
      onDragLeave={() => setDragging(false)}
      onDrop={event => { event.preventDefault(); setDragging(false); choose(event.dataTransfer.files); }}>
      <label htmlFor="document-files">Select PDF files</label>
      <input ref={input} id="document-files" type="file" aria-describedby="document-file-help" accept=".pdf,application/pdf" multiple
        disabled={busy} onChange={event => choose(event.target.files)} />
      <p id="document-file-help">or drag up to 10 PDFs here (25 MB per file)</p>
    </div>
    <label className="upload-question-label" htmlFor="upload-question">Ask about this PDF (optional)</label>
    <textarea id="upload-question" value={question} maxLength={2000} disabled={busy} onChange={event => setQuestion(event.target.value)} placeholder="What would you like to know about the object?" />
    {files.length > 0 && <div aria-live="polite"><p>{files.length} selected: {files.map(f => f.name).join(', ')}</p>
      <button type="button" className="document-submit" onClick={() => void submit()} disabled={busy}>{busy ? 'Adding…' : question.trim() ? 'Upload and ask' : 'Add documents'}</button></div>}
    {fileProgress.length > 0 && <ol className="upload-file-progress" aria-label="Per-file upload progress">
      {fileProgress.map((file, index) => <li key={`${file.filename}-${index}`}>
        <strong>{file.filename}</strong>
        <span data-state={file.state}>{file.result?.status === 'added' ? 'Added' : file.result?.status === 'duplicate' ? 'Duplicate' : file.result?.status === 'rejected' ? 'Rejected' : file.state === 'queued' ? 'Waiting' : file.state === 'processing' ? 'In progress' : file.state === 'failed' ? 'Needs attention' : 'Complete'}</span>
        {(file.phase || file.result?.reason || file.result?.duration_ms !== undefined) && <small>
          {file.phase || file.result?.reason || ''}{file.result?.duration_ms !== undefined ? ` · ${file.result.duration_ms} ms` : ''}
        </small>}
      </li>)}
    </ol>}
    {busy && <div role="status">{status || 'Uploading PDF…'} {!question.trim() && <><progress max="100" value={progress} aria-label="Documents completed" /> {progress}% complete</>}</div>}
    {answer && <p aria-live="polite" className="upload-answer">{answer}</p>}
    {error && <p role="alert" className="document-error">{error}</p>}
    {results.length > 0 && <section aria-label="Upload results" aria-live="polite" className="document-results">
      <h2>Results</h2>
      {results.map((result, index) => <article key={index}>
        <strong>{result.filename}</strong><span className="document-status">{result.status}</span>
        {result.reason && <p>{result.reason}</p>}
        {result.duration_ms !== undefined && <p>Processing time: {result.duration_ms} ms</p>}
        {result.steps?.length ? <details><summary>Processing steps</summary><ul className="upload-step-list">{result.steps.map((step, stepIndex) => <li key={`${step.name}-${stepIndex}`}><span>{phaseLabels[step.name] || step.name}</span><span>{step.duration_ms} ms</span></li>)}</ul></details> : null}
        {result.publication === 'pending' && <p>Awaiting museum approval before this artifact becomes public.</p>}
        {result.artifact_id && result.publication !== 'pending' && result.publication !== 'unpublished' && <div className="document-actions">
          <Link to={'/artifact/' + encodeURIComponent(result.artifact_id)}>Open artifact</Link>
          {result.pdf_url && <a href={result.pdf_url} download>Download QR-stamped PDF</a>}
          <Link to={'/artifact/' + encodeURIComponent(result.artifact_id) + '#chat'}>Ask the guide</Link>
        </div>}
      </article>)}
    </section>}
  </section>;
}
