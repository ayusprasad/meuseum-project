import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Route, Routes, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './auth';
import LoginPage from './LoginPage';
import { ErrorBoundary } from './ErrorBoundary';
import './style.css';

import ScanPage from './ScanPage';

const ArtifactPage = lazy(() => import('./ArtifactPage'));
const AddDocumentPage = lazy(() => import('./AddDocumentPage'));
const CollectionPage = lazy(() => import('./CollectionPage'));
const CuratorPage = lazy(() => import('./CuratorPage'));
const ManagerPage = lazy(() => import('./ManagerPage'));
const ReportPage = lazy(() => import('./ReportPage'));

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
  const location = useLocation();
  const { identity, loading, logout } = useAuth();
  const [dark, setDark] = useState(localStorage.theme === 'dark');
  const [online, setOnline] = useState(typeof navigator !== 'undefined' ? navigator.onLine : true);
  const [backendOk, setBackendOk] = useState(true);
  const [checking, setChecking] = useState(false);
  const [museumName, setMuseumName] = useState('Museum Guide');

  useEffect(() => {
    const refreshName = () => { void fetch('/api/site-settings').then(response => response.ok ? response.json() : null)
      .then(value => { if (value?.museum_name) setMuseumName(value.museum_name); }).catch(() => {}); };
    refreshName();
    window.addEventListener('museum-settings-changed', refreshName);
    return () => window.removeEventListener('museum-settings-changed', refreshName);
  }, []);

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
            {museumName.toUpperCase()}
          </span>
        </Link>
        <span className="top-note">A CLOSER LOOK AT THE COLLECTION</span>
        {!loading && identity?.role !== 'AUDIENCE' && <Link className="add-document-link" to="/add-document">Add document</Link>}
        {!loading && identity?.role === 'CURATOR' && <Link to="/curator">My uploads</Link>}
        {!loading && identity?.role === 'MANAGER' && <Link to="/manager">Dashboard</Link>}
        {!loading && <span className="role-badge" aria-label={'Role: ' + (identity?.guest ? 'guest audience' : identity?.role || 'unavailable')}>{identity?.guest ? 'VISITOR' : identity?.role || 'OFFLINE'}</span>}
        {!loading && (identity?.guest ? <Link to="/login">Staff sign in</Link> : <button type="button" onClick={() => void logout()}>Log out</button>)}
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
              <Route path="/login" element={<LoginPage />} />
              <Route path="/setup" element={<LoginPage setup />} />
              <Route path="/curator" element={<CuratorPage />} />
              <Route path="/manager" element={<ManagerPage />} />
              <Route path="/report" element={<ReportPage />} />
              <Route path="/collection" element={<CollectionPage />} />
              <Route path="*" element={<NotFound />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </main>
      <footer>
        <span>{museumName.toUpperCase()}</span>
        <span>Art, a little closer.</span>
        <Link to={'/report?from=' + encodeURIComponent(location.pathname)}>Report a problem</Link>
      </footer>
    </>
  );
}

createRoot(document.getElementById('root')!).render(
  <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <AuthProvider><App /></AuthProvider>
  </BrowserRouter>
);
