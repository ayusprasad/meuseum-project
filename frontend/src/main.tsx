import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Route, Routes, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './auth';
import { ErrorBoundary } from './ErrorBoundary';
import './style.css';

const ScanPage = lazy(() => import('./ScanPage'));
const LoginPage = lazy(() => import('./LoginPage'));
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
  const [healthState, setHealthState] = useState<'checking' | 'ready' | 'warming' | 'slow' | 'unreachable'>('checking');
  const [checking, setChecking] = useState(false);
  const healthStateRef = useRef(healthState);
  const failuresRef = useRef(0);
  const healthInFlight = useRef(false);
  const healthTimer = useRef<number | null>(null);
  const checkHealthRef = useRef<() => void>(() => {});
  const museumName = 'Museum Guide';

  useEffect(() => { healthStateRef.current = healthState; }, [healthState]);

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    localStorage.theme = dark ? 'dark' : 'light';
  }, [dark]);

  const checkHealth = useCallback(async () => {
    if (healthInFlight.current) return;
    healthInFlight.current = true;
    setChecking(true);
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 3000);
    const schedule = (delay: number) => {
      if (healthTimer.current !== null) window.clearTimeout(healthTimer.current);
      healthTimer.current = window.setTimeout(() => { healthTimer.current = null; checkHealthRef.current(); }, delay);
    };
    try {
      const r = await fetch('/api/health', { signal: ctrl.signal });
      if (!r.ok) {
        failuresRef.current = 0;
        setHealthState('slow');
        schedule(r.status === 429 || r.status === 503 ? 5000 : 15000);
        return;
      }
      const health = await r.json();
      failuresRef.current = 0;
      const stages = health.readiness || {};
      if (stages.models === 'warming' || stages.ollama === 'warming') {
        setHealthState('warming');
        schedule(2000);
      } else if (stages.models === 'unavailable' || stages.ollama === 'unavailable') {
        setHealthState('slow');
        schedule(15000);
      } else {
        setHealthState('ready');
        schedule(30000);
      }
    } catch {
      failuresRef.current += 1;
      setHealthState(failuresRef.current >= 2 ? 'unreachable' : 'slow');
      const backoff = Math.min(30000, 2000 * (2 ** Math.min(failuresRef.current - 1, 4)));
      schedule(backoff);
    } finally {
      window.clearTimeout(tid);
      healthInFlight.current = false;
      setChecking(false);
    }
  }, []);

  useEffect(() => { checkHealthRef.current = () => { void checkHealth(); }; }, [checkHealth]);

  const reportBackendState = useCallback((responsive: boolean) => {
    if (!responsive) {
      void checkHealth();
      return;
    }
    failuresRef.current = 0;
    if (healthStateRef.current === 'slow' || healthStateRef.current === 'unreachable') {
      void checkHealth();
    }
  }, [checkHealth]);

  useEffect(() => {
    const onOnline = () => {
      setOnline(true);
      void checkHealth();
    };
    const onOffline = () => setOnline(false);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    void checkHealth();
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      if (healthTimer.current !== null) window.clearTimeout(healthTimer.current);
    };
  }, [checkHealth]);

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
        {!loading && identity && identity.auth_enabled && !identity.guest && <Link to="/change-password">Change password</Link>}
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
      {(!online || healthState === 'warming' || healthState === 'slow' || healthState === 'unreachable') && (
        <div className="status-banner" role="alert">
          <span>
            {!online
              ? 'You appear to be offline. Reconnect to load artifacts and ask questions.'
              : healthState === 'warming'
                ? 'The guide is warming up. You can browse while local search loads.'
                : healthState === 'slow'
                  ? 'The guide is responding slowly or is temporarily busy. Retrying automatically.'
                  : 'The guide server is unreachable after repeated failed health checks.'}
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
              <Route path="/" element={<ScanPage onBackendState={reportBackendState} />} />
              <Route path="/artifact/:id" element={<ArtifactPage onBackendState={reportBackendState} />} />
              <Route path="/add-document" element={<AddDocumentPage />} />
              <Route path="/login" element={<LoginPage />} />
              <Route path="/setup" element={<LoginPage setup />} />
              <Route path="/change-password" element={<LoginPage changePassword />} />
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
