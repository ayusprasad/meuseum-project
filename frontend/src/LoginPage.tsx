import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiFetch, useAuth } from './auth';

export default function LoginPage({ setup = false }: { setup?: boolean }) {
  const { identity, login, refresh } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [current, setCurrent] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [setupAvailable, setSetupAvailable] = useState(false);
  const [setupChecked, setSetupChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    fetch('/api/auth/setup').then(r => r.json()).then(v => { setSetupAvailable(!!v.available); setSetupChecked(true); })
      .catch(() => setSetupChecked(true));
  }, []);
  async function submit(event: FormEvent) {
    event.preventDefault(); setError(''); setBusy(true);
    try {
      if (setup) {
        const response = await apiFetch('/api/auth/bootstrap', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password }) });
        if (!response.ok) throw new Error('Setup was unavailable. Check that you are on this computer and the account is new.');
        navigate('/login');
      } else if (identity?.must_change_password) {
        const response = await apiFetch('/api/auth/password', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ current_password: current, new_password: newPassword }) });
        if (response.status === 401) {
          const payload = await response.json().catch(() => ({}));
          if (payload.message === 'Please sign in') await refresh();
        }
        if (!response.ok) throw new Error('Could not change password. Check the current password and use at least 12 characters.');
        await refresh(); navigate(identity.role === 'MANAGER' ? '/manager' : identity.role === 'CURATOR' ? '/curator' : '/');
      } else {
        const next = await login(username, password);
        navigate(next.must_change_password ? '/login' : next.role === 'MANAGER' ? '/manager' : next.role === 'CURATOR' ? '/curator' : '/');
      }
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Please try again.'); }
    finally { setBusy(false); }
  }
  const changing = !setup && !!identity?.must_change_password;
  if (setup && setupChecked && !setupAvailable) {
    return <section className="access-page"><Link to="/">← Return to scanner</Link>
      <h1>Setup unavailable</h1>
      <p>First-time setup works only on this computer before any staff account exists.</p>
      <p><Link to="/login">Go to staff sign in</Link></p>
    </section>;
  }
  return <section className="access-page"><Link to="/">← Return to scanner</Link>
    <h1>{setup ? 'Create first manager' : changing ? 'Change your password' : 'Sign in'}</h1>
    <p>{setup ? 'This one-time setup works only on this computer. Choose a password of at least 12 characters.' :
      changing ? 'Your manager has asked you to set a new password before continuing.' : 'Museum staff can sign in here. Visitors can scan without an account.'}</p>
    <form onSubmit={event => void submit(event)}>
      {!changing && <><label htmlFor="login-name">Username</label><input id="login-name" autoComplete="username" required value={username} onChange={e => setUsername(e.target.value)} /></>}
      {changing ? <><label htmlFor="current-password">Current password</label><input id="current-password" type="password" autoComplete="current-password" required value={current} onChange={e => setCurrent(e.target.value)} />
        <label htmlFor="new-password">New password</label><input id="new-password" type="password" autoComplete="new-password" minLength={12} required value={newPassword} onChange={e => setNewPassword(e.target.value)} /></> :
        <><label htmlFor="login-password">Password</label><input id="login-password" type="password" autoComplete={setup ? 'new-password' : 'current-password'} minLength={setup ? 12 : undefined} required value={password} onChange={e => setPassword(e.target.value)} /></>}
      <button type="submit" disabled={busy}>{busy ? 'Please wait…' : setup ? 'Create manager' : changing ? 'Save new password' : 'Sign in'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {!setup && setupAvailable && <p><Link to="/setup">Set up the first manager account</Link></p>}
  </section>;
}
