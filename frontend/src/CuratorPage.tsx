import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { apiFetch, useAuth } from './auth';
import './staff.css';

type Upload = { id: string; created_at: string; filename: string; artifact_id: string | null;
  status: string; reason: string | null; uploader?: string | null; publication_state?: string | null };

function formatTimestamp(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}

function statusTone(value: string) {
  const status = value.toLowerCase();
  if (['published', 'unique', 'added', 'approved', 'ready'].includes(status)) return 'success';
  if (['pending', 'unpublished', 'duplicate', 'review'].includes(status)) return 'warning';
  if (['deleted', 'rejected', 'failed', 'error'].includes(status)) return 'danger';
  return 'neutral';
}

export default function CuratorPage() {
  const { identity, loading, refresh: refreshAuth } = useAuth();
  const [items, setItems] = useState<Upload[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [search, setSearch] = useState('');
  const visibleItems = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    if (!query) return items;
    return items.filter(item => [item.filename, item.artifact_id, item.status, item.reason, item.uploader]
      .some(value => String(value || '').toLocaleLowerCase().includes(query)));
  }, [items, search]);
  async function refresh() {
    try {
      const response = await apiFetch('/api/curator/uploads');
      if (response.status === 401) { await refreshAuth(); return; }
      if (!response.ok) throw new Error('Could not load uploads');
      setItems((await response.json()).items);
      setError('');
    } catch { setError('Could not load uploads. Please retry.'); }
  }
  useEffect(() => { if (!loading && identity?.role !== 'AUDIENCE') void refresh(); }, [loading, identity?.role]);
  async function change(id: string, action: string) {
    setBusy(id); setError('');
    try {
      const response = await apiFetch('/api/curator/uploads/' + encodeURIComponent(id) + '/' + action, { method: 'POST' });
      if (response.status === 401) { await refreshAuth(); return; }
      if (!response.ok) throw new Error('Action unavailable');
      await refresh();
    } catch { setError('Could not update this document. Please retry.'); }
    finally { setBusy(''); }
  }
  if (loading) return <div className="skeleton" role="status">Checking access…</div>;
  if (!identity || identity.role === 'AUDIENCE') return <section className="access-page"><h1>Staff access</h1><p>Sign in as a curator or manager to add documents.</p><Link to="/login">Sign in</Link></section>;
  return <section className="staff-page curator-page"><Link to="/">← Scanner</Link><h1>{identity.role === 'MANAGER' ? 'All uploads' : 'My uploads'}</h1>
    <p>Add PDFs for artifacts, paintings and related exhibits. Each file gets an automatic type and duplicate check.</p>
    <p className="staff-inline"><Link className="staff-action" to="/add-document">Add a document</Link> <button type="button" onClick={() => void refresh()}>Refresh</button></p>
    {error && <p role="alert">{error}</p>}
    <div className="staff-search">
      <label htmlFor="upload-search">Search documents</label>
      <input id="upload-search" type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="File name, artifact ID, or status" />
      <span role="status">{visibleItems.length} of {items.length} documents</span>
    </div>
    {visibleItems.length ? <div className="table-wrap" role="region" aria-label="Document history" tabIndex={0}><table><caption>Document history</caption><thead><tr><th scope="col">Document</th><th scope="col">Uploaded</th><th scope="col">Result</th><th scope="col">Actions</th></tr></thead><tbody>
      {visibleItems.map(item => <tr key={item.id} aria-label={`${item.filename}, ${item.status}${item.artifact_id ? `, artifact ${item.artifact_id}` : ''}`}><td><strong>{item.filename}</strong>{identity.role === 'MANAGER' && <small> by {item.uploader || 'Legacy upload'}</small>}</td>
        <td>{formatTimestamp(item.created_at)}</td><td><span className="staff-status-pill" data-tone={statusTone(item.status)}>{item.status}</span>{item.publication_state && <small>Visibility: {item.publication_state}</small>}{item.reason && <small>{item.reason}</small>}</td>
        <td>{item.artifact_id ? <div className="staff-inline">{item.publication_state !== 'unpublished' && item.publication_state !== 'deleted' && <Link to={'/artifact/' + encodeURIComponent(item.artifact_id)}>Open</Link>}
          {item.artifact_id.startsWith('UPL-') && item.status === 'UNIQUE' && <><a href={'/api/curator/uploads/' + encodeURIComponent(item.artifact_id) + '/pdf'}>QR PDF</a>
          {item.publication_state === 'published' && <button aria-label={`Unpublish ${item.filename}`} disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'unpublish')}>Unpublish</button>}
          {item.publication_state !== 'deleted' && <button aria-label={`Soft delete ${item.filename}`} disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'delete')}>Soft delete</button>}
          {identity.role === 'MANAGER' && item.publication_state === 'deleted' && <button aria-label={`Restore ${item.filename}`} disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'restore')}>Restore</button>}
          {identity.role === 'MANAGER' && item.publication_state !== 'published' && item.publication_state !== 'deleted' && <button aria-label={`Approve ${item.filename}`} disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'approve')}>Approve</button>}</>}
        </div> : '—'}</td></tr>)}
    </tbody></table></div> : items.length ? <p className="staff-empty">No documents match that search.</p> : <p className="staff-empty">No documents yet. Use “Add a document” to begin.</p>}
  </section>;
}
