import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom';
import { ErrorBoundary } from './ErrorBoundary';
import './style.css';

import ScanPage from './ScanPage';

const ArtifactPage = lazy(() => import('./ArtifactPage'));
const AddDocumentPage = lazy(() => import('./AddDocumentPage'));
const CollectionPage = lazy(() => import('./CollectionPage'));

function NotFound() {
  return (
    <div className="empty">
      <h1>Page not found</h1>
      <p>This link does not match a page in the museum guide.</p>
      <Link className="not-found-link" to="/">
        ← Scan an artifact
      </Link>
    </div>
  );
}

function App() {
  const [dark, setDark] = useState(localStorage.theme === 'dark');
  const [online, setOnline] = useState(typeof navigator !== 'undefined' ? navigator.onLine : true);
  const [backendOk, setBackendOk] = useState(true);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    localStorage.theme = dark ? 'dark' : 'light';
  }, [dark]);

  const checkHealth = useCallback(async () => {
    setChecking(true);
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 5000);
    try {
      const r = await fetch('/api/health', { signal: ctrl.signal });
      setBackendOk(r.ok);
    } catch {
      setBackendOk(false);
    } finally {
      window.clearTimeout(tid);
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    const onOnline = () => {
      setOnline(true);
      void checkHealth();
    };
    const onOffline = () => setOnline(false);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, [checkHealth]);

  useEffect(() => {
    if (backendOk || !online) return;
    const id = window.setInterval(() => void checkHealth(), 5000);
    return () => window.clearInterval(id);
  }, [backendOk, online, checkHealth]);

  return (
    <>
      <header className="topbar">
        <Link className="brand" to="/">
          <span className="brand-icon" aria-hidden="true">
            ✳
          </span>
          <span>
            MUSEUM <strong>GUIDE</strong>
          </span>
        </Link>
        <span className="top-note">A CLOSER LOOK AT THE COLLECTION</span>
        <Link className="add-document-link" to="/add-document">Add document</Link>
        <button
          type="button"
          className="theme"
          onClick={() => setDark(!dark)}
          aria-label="Toggle color theme"
        >
          {dark ? '☀' : '☾'}
        </button>
      </header>
      {(!online || !backendOk) && (
        <div className="status-banner" role="alert">
          <span>
            {!online
              ? 'You appear to be offline. Reconnect to load artifacts and ask questions.'
              : 'Guide server is temporarily unreachable. Checking connection…'}
          </span>
          <button
            type="button"
            className="banner-retry"
            disabled={checking}
            onClick={() => void checkHealth()}
          >
            {checking ? 'Checking…' : 'Retry connection'}
          </button>
        </div>
      )}
      <main>
        <ErrorBoundary>
          <Suspense fallback={<div className="skeleton" aria-label="Loading page" role="status" />}>
            <Routes>
              <Route path="/" element={<ScanPage onBackendState={setBackendOk} />} />
              <Route path="/artifact/:id" element={<ArtifactPage onBackendState={setBackendOk} />} />
              <Route path="/add-document" element={<AddDocumentPage />} />
              <Route path="/collection" element={<CollectionPage />} />
              <Route path="*" element={<NotFound />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </main>
      <footer>
        <span>THE MUSEUM GUIDE</span>
        <span>Art, a little closer.</span>
      </footer>
    </>
  );
}

createRoot(document.getElementById('root')!).render(
  <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <App />
  </BrowserRouter>
);
