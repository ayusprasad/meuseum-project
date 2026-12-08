import { createContext, useContext, useEffect, useState } from 'react';
import type { ReactNode } from 'react';

export type Identity = { id: number | null; username: string | null; display_name?: string | null;
  role: 'AUDIENCE' | 'CURATOR' | 'MANAGER'; guest: boolean; auth_enabled: boolean;
  must_change_password: boolean; csrf_token?: string | null };

let csrfToken = '';
export function apiFetch(input: RequestInfo | URL, init: RequestInit = {}) {
  const method = (init.method || 'GET').toUpperCase();
  const headers = new Headers(init.headers);
  if (csrfToken && !['GET', 'HEAD', 'OPTIONS'].includes(method)) headers.set('X-CSRF-Token', csrfToken);
  return fetch(input, { ...init, headers, credentials: 'same-origin' });
}

type AuthContextType = { identity: Identity | null; loading: boolean; refresh: () => Promise<void>;
  login: (username: string, password: string) => Promise<Identity>;
  logout: () => Promise<void> };
const AuthContext = createContext<AuthContextType | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [loading, setLoading] = useState(true);
  async function refresh() {
    try {
      const response = await fetch('/api/auth/me', { credentials: 'same-origin' });
      if (!response.ok) throw new Error('Sign-in status unavailable');
      const next = await response.json() as Identity;
      csrfToken = next.csrf_token || '';
      setIdentity(next);
    } catch { csrfToken = ''; setIdentity(null); }
    finally { setLoading(false); }
  }
  useEffect(() => { void refresh(); }, []);
  async function login(username: string, password: string) {
    const response = await fetch('/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }), credentials: 'same-origin' });
    if (!response.ok) throw new Error('Sign-in failed. Check your details or try again later.');
    const next = await response.json() as Identity;
    csrfToken = next.csrf_token || '';
    setIdentity({ ...next, guest: false, auth_enabled: true });
    return next;
  }
  async function logout() {
    await apiFetch('/api/auth/logout', { method: 'POST' });
    csrfToken = '';
    await refresh();
  }
  return <AuthContext.Provider value={{ identity, loading, refresh, login, logout }}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error('AuthProvider missing');
  return value;
}
