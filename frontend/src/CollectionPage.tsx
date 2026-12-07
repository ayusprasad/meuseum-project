import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

type Entry = { id: string; name: string; source: string; uploaded_at?: number; image_url: string };
export default function CollectionPage() {
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<Entry[]>([]);
  const [error, setError] = useState('');
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch('/api/artifacts?limit=24&offset=' + offset + '&search=' + encodeURIComponent(search), { signal: controller.signal });
        if (!response.ok) throw new Error('The collection could not be loaded.');
        const result = await response.json();
        setItems(old => offset ? [...old, ...result.items] : result.items);
        setTotal(result.total);
        setError('');
      } catch (cause) { if (!(cause instanceof Error && cause.name === 'AbortError')) setError('The collection could not be loaded.'); }
      finally { if (!controller.signal.aborted) setLoading(false); }
    }, 180);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [search, offset]);
  return <div className="add-document-page">
    <Link className="back" to="/">← Back to scanner</Link>
    <h1>Explore the collection</h1>
    <label htmlFor="collection-search">Find an object by name or artifact ID</label>
    <input className="collection-search" id="collection-search" value={search} onChange={event => { setSearch(event.target.value); setOffset(0); }} />
    {error && <p role="alert">{error}</p>}
    <div className="collection-grid" aria-live="polite">
      {items.map(item => <article key={item.id}>
        <Link to={'/artifact/' + item.id}><img src={item.image_url} alt="" loading="lazy" /><h2>{item.name}</h2></Link>
        <p>{item.id}</p>
        {item.source === 'uploaded' && <span className="community-badge">Community-added</span>}
      </article>)}
    </div>
    {items.length < total && <button className="document-submit" disabled={loading} onClick={() => setOffset(items.length)}>{loading ? 'Loading…' : 'Show more objects'}</button>}
  </div>;
}
