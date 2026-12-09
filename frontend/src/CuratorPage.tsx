import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { apiFetch, useAuth } from './auth';

type Upload = { id: string; created_at: string; filename: string; artifact_id: string | null;
  status: string; reason: string | null; uploader?: string | null; publication_state?: string | null };

export default function CuratorPage() {
  const { identity, loading, refresh: refreshAuth } = useAuth();
  const [items, setItems] = useState<Upload[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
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
  return <section className="staff-page"><Link to="/">← Scanner</Link><h1>{identity.role === 'MANAGER' ? 'All uploads' : 'My uploads'}</h1>
    <p>Add PDFs for artifacts, paintings and related exhibits. Each file gets an automatic type and duplicate check.</p>
    <p><Link className="staff-action" to="/add-document">Add a document</Link> <button onClick={() => void refresh()}>Refresh</button></p>
    {error && <p role="alert">{error}</p>}
    {items.length ? <div className="table-wrap" tabIndex={0}><table><caption>Document history</caption><thead><tr><th scope="col">Document</th><th scope="col">Uploaded</th><th scope="col">Result</th><th scope="col">Actions</th></tr></thead><tbody>
      {items.map(item => <tr key={item.id}><td><strong>{item.filename}</strong>{identity.role === 'MANAGER' && <small> by {item.uploader || 'Legacy upload'}</small>}</td>
        <td>{new Date(item.created_at).toLocaleString()}</td><td>{item.status}{item.publication_state && <small>Visibility: {item.publication_state}</small>}{item.reason && <small>{item.reason}</small>}</td>
        <td>{item.artifact_id ? <div className="staff-inline">{item.publication_state !== 'unpublished' && item.publication_state !== 'deleted' && <Link to={'/artifact/' + encodeURIComponent(item.artifact_id)}>Open</Link>}
          {item.artifact_id.startsWith('UPL-') && item.status === 'UNIQUE' && <><a href={'/api/curator/uploads/' + encodeURIComponent(item.artifact_id) + '/pdf'}>QR PDF</a>
          {item.publication_state === 'published' && <button disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'unpublish')}>Unpublish</button>}
          {item.publication_state !== 'deleted' && <button disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'delete')}>Soft delete</button>}
          {identity.role === 'MANAGER' && item.publication_state === 'deleted' && <button disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'restore')}>Restore</button>}
          {identity.role === 'MANAGER' && item.publication_state !== 'published' && item.publication_state !== 'deleted' && <button disabled={busy === item.artifact_id} onClick={() => void change(item.artifact_id!, 'approve')}>Approve</button>}</>}
        </div> : '—'}</td></tr>)}
    </tbody></table></div> : <p>No documents yet. Use “Add a document” to begin.</p>}
  </section>;
}
