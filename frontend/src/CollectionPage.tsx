import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import './collection.css';

type Entry = { id: string; name: string; source: string; uploaded_at?: number; image_url: string };

export default function CollectionPage() {
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<Entry[]>([]);
  const [brokenImages, setBrokenImages] = useState<Set<string>>(() => new Set());
  const [error, setError] = useState('');
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const response = await fetch(
          '/api/artifacts?limit=24&offset=' + offset + '&search=' + encodeURIComponent(search),
          { signal: controller.signal },
        );
        if (!response.ok) throw new Error('The collection could not be loaded.');
        const result = await response.json();
        const nextItems = Array.isArray(result.items) ? result.items as Entry[] : [];
        setItems((old) => offset ? [...old, ...nextItems] : nextItems);
        setTotal(Number.isFinite(result.total) ? result.total : nextItems.length);
        setError('');
      } catch (cause) {
        if (!(cause instanceof Error && cause.name === 'AbortError')) {
          setError('The collection could not be loaded. Check your connection and try again.');
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 180);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [search, offset]);

  function updateSearch(value: string) {
    setSearch(value);
    setOffset(0);
    setItems([]);
    setTotal(0);
    setBrokenImages(new Set());
    setError('');
  }

  return <div className="add-document-page collection-page">
    <Link className="back" to="/">← Back to scanner</Link>
    <header className="collection-heading">
      <div>
        <p className="eyebrow small">EXPLORE THE MUSEUM</p>
        <h1>Explore the collection</h1>
      </div>
      <p>Find an object by name or artifact ID.</p>
    </header>
    <div className="collection-tools">
      <div className="collection-search-wrap">
        <label htmlFor="collection-search">Search the collection</label>
        <input
          className="collection-search"
          id="collection-search"
          value={search}
          onChange={(event) => updateSearch(event.target.value)}
          autoComplete="off"
        />
        {search && <button className="collection-clear" type="button" aria-label="Clear search" onClick={() => updateSearch('')}>
          Clear
        </button>}
      </div>
      <p className="collection-count" role="status" aria-live="polite">
        {loading && items.length === 0 ? 'Finding objects…' : `Showing ${items.length} of ${total} ${total === 1 ? 'object' : 'objects'}`}
      </p>
    </div>
    {error && <p className="visitor-error" role="alert">{error}</p>}
    {!error && !loading && items.length === 0 && (
      <section className="collection-empty" aria-live="polite">
        <span aria-hidden="true">⌕</span>
        <h2>{search ? 'No objects found' : 'No objects in the collection yet'}</h2>
        <p>{search ? 'Try another name or artifact ID.' : 'Objects will appear here when they are available.'}</p>
        {search && <button className="collection-clear collection-empty-clear" type="button" onClick={() => updateSearch('')}>Clear search</button>}
      </section>
    )}
    {items.length > 0 && <div className="collection-grid">
      {items.map((item) => <article key={item.id}>
        <Link className="collection-item-link" to={'/artifact/' + encodeURIComponent(item.id)}>
          <span className="collection-image-frame">
            {brokenImages.has(item.id) ? <span className="collection-image-fallback" aria-label={`Image unavailable for ${item.name}`} role="img">Image unavailable</span> :
              <img
                src={item.image_url}
                alt=""
                loading="lazy"
                decoding="async"
                onError={() => setBrokenImages((current) => new Set(current).add(item.id))}
              />}
          </span>
          <h2>{item.name}</h2>
        </Link>
        <p className="collection-id">{item.id}</p>
        {item.source === 'uploaded' && <span className="community-badge">Community-added</span>}
      </article>)}
    </div>}
    {items.length < total && <button className="document-submit collection-more" disabled={loading} onClick={() => setOffset(items.length)}>
      {loading ? 'Loading…' : 'Show more objects'}
    </button>}
  </div>;
}
