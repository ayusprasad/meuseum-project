import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Route, Routes, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './auth';
import { ErrorBoundary } from './ErrorBoundary';
const CollectionPage = lazy(() => import('./CollectionPage'));
import './styles/tokens.css';
import './style.css';

const ScanPage = lazy(() => import('./ScanPage'));
const LoginPage = lazy(() => import('./LoginPage'));
const ArtifactPage = lazy(() => import('./ArtifactPage'));
const AddDocumentPage = lazy(() => import('./AddDocumentPage'));
const CuratorPage = lazy(() => import('./CuratorPage'));
const ManagerPage = lazy(() => import('./ManagerPage'));
const ReportPage = lazy(() => import('./ReportPage'));
const DesignGallery = lazy(() => import('./components/DesignGallery'));

function NavigationLinks({ identity, loading, logout, onNavigate }: {
  identity: ReturnType<typeof useAuth>['identity'];
  loading: boolean;
  logout: () => Promise<void>;
  onNavigate?: () => void;
}) {
  return <>
    {!loading && identity?.role !== 'AUDIENCE' && <Link onClick={onNavigate} className="add-document-link" to="/add-document">Add document</Link>}
    {!loading && identity?.role === 'CURATOR' && <Link onClick={onNavigate} to="/curator">My uploads</Link>}
    {!loading && identity?.role === 'MANAGER' && <Link onClick={onNavigate} to="/manager">Dashboard</Link>}
    {!loading && identity && identity.auth_enabled && !identity.guest && <Link onClick={onNavigate} to="/change-password">Change password</Link>}
    {!loading && (identity?.guest ? <Link onClick={onNavigate} to="/login">Staff sign in</Link> : <button type="button" onClick={() => { onNavigate?.(); void logout(); }}>Log out</button>)}
  </>;
}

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
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const mobileNavRef = useRef<HTMLDialogElement>(null);
  const [online, setOnline] = useState(typeof navigator !== 'undefined' ? navigator.onLine : true);
  const [healthState, setHealthState] = useState<'checking' | 'ready' | 'warming' | 'slow' | 'unreachable'>('checking');
  const [checking, setChecking] = useState(false);
  const healthStateRef = useRef(healthState);
  const failuresRef = useRef(0);
  const healthInFlight = useRef(false);
  const healthTimer = useRef<number | null>(null);
  const checkHealthRef = useRef<() => void>(() => {});
  const museumName = 'Museum Guide';
  const canDesign = Boolean((import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV) || identity?.role === 'MANAGER';

  const toggleMobileNav = () => {
    const dialog = mobileNavRef.current;
    if (!dialog) return;
    if (dialog.open) dialog.close();
    else { dialog.showModal(); setMobileNavOpen(true); }
  };

  useEffect(() => { healthStateRef.current = healthState; }, [healthState]);

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    localStorage.theme = dark ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? '#16261f' : '#f7f5ef');
  }, [dark]);

  const checkHealth = useCallback(async () => {
    if (healthInFlight.current) return;
    healthInFlight.current = true;
    setChecking(true);
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 8000);
    const schedule = (delay: number) => {
      if (healthTimer.current !== null) window.clearTimeout(healthTimer.current);
      healthTimer.current = window.setTimeout(() => { healthTimer.current = null; checkHealthRef.current(); }, delay);
    };
    try {
      const r = await fetch('/api/health', { signal: ctrl.signal });
      if (!r.ok) {
        failuresRef.current += 1;
        if (failuresRef.current >= 2) setHealthState('slow');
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
      if (failuresRef.current >= 2) {
        setHealthState(failuresRef.current >= 3 ? 'unreachable' : 'slow');
      }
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
      <a className="skip-link" href="#main-content">Skip to main content</a>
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
        <button
          type="button"
          className="mobile-nav-trigger"
          aria-label={mobileNavOpen ? 'Close navigation menu' : 'Open navigation menu'}
          aria-controls="site-nav-drawer"
          aria-expanded={mobileNavOpen}
          onClick={toggleMobileNav}
        >
          <svg aria-hidden="true" focusable="false" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
        </button>
        <nav className="primary-nav" aria-label="Primary">
          <NavigationLinks identity={identity} loading={loading} logout={logout} />
        </nav>
        <dialog
          ref={mobileNavRef}
          id="site-nav-drawer"
          className="site-nav-dialog"
          aria-label="Primary navigation"
          onClose={() => setMobileNavOpen(false)}
        >
          <div className="site-nav-panel">
            <div className="site-nav-heading">
              <strong>{museumName}</strong>
              <button type="button" className="site-nav-close" onClick={() => mobileNavRef.current?.close()} aria-label="Close navigation menu">×</button>
            </div>
            <nav className="site-nav-links" aria-label="Primary">
              <NavigationLinks identity={identity} loading={loading} logout={logout} onNavigate={() => mobileNavRef.current?.close()} />
            </nav>
          </div>
        </dialog>
        {!loading && <span className="role-badge" aria-label={'Role: ' + (identity?.guest ? 'guest audience' : identity?.role || 'unavailable')}>{identity?.guest ? 'VISITOR' : identity?.role || 'OFFLINE'}</span>}
        <button
          type="button"
          className="theme"
          onClick={() => setDark(!dark)}
          aria-label="Toggle color theme"
          aria-pressed={dark}
          title={dark ? 'Use light theme' : 'Use dark theme'}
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
      <main id="main-content" tabIndex={-1}>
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
              <Route path="/design" element={canDesign ? <DesignGallery /> : <NotFound />} />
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
