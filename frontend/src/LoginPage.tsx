import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiFetch, useAuth } from './auth';
import './staff.css';

export default function LoginPage({ setup = false, changePassword = false }: { setup?: boolean; changePassword?: boolean }) {
  const { identity, login, refresh } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [current, setCurrent] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [recovering, setRecovering] = useState(false);
  const [setupAvailable, setSetupAvailable] = useState(false);
  const [setupChecked, setSetupChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const changing = !setup && !recovering && (changePassword || !!identity?.must_change_password);
  useEffect(() => {
    fetch('/api/auth/setup').then(r => r.json()).then(v => { setSetupAvailable(!!v.available); setSetupChecked(true); })
      .catch(() => setSetupChecked(true));
  }, []);
  async function submit(event: FormEvent) {
    event.preventDefault(); setError(''); setSaved(''); setBusy(true);
    try {
      if (setup) {
        if (!password.length) throw new Error('Password cannot be empty.');
        if (password.length > 1024) throw new Error('Password must be 1024 characters or fewer.');
        const response = await apiFetch('/api/auth/bootstrap', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, password }) });
        if (!response.ok) {
          const payload = await response.json().catch(() => ({}));
          throw new Error(payload.message || 'Setup was unavailable. Check that you are on this computer and the account is new.');
        }
        navigate('/login');
      } else if (recovering) {
        if (!newPassword.length || newPassword.length > 1024) throw new Error('Enter a new password of 1 to 1024 characters.');
        if (newPassword !== confirmPassword) throw new Error('New passwords do not match.');
        const response = await apiFetch('/api/auth/recover', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, code: recoveryCode, new_password: newPassword }) });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.detail || 'Could not reset password. Check the code and try again.');
        setRecoveryCode(''); setNewPassword(''); setConfirmPassword(''); setRecovering(false);
        setSaved('Password saved. Sign in with the new password.');
      } else if (changing) {
        if (!newPassword.length) throw new Error('Password cannot be empty.');
        if (newPassword.length > 1024) throw new Error('Password must be 1024 characters or fewer.');
        const wasForced = !!identity?.must_change_password;
        const response = await apiFetch('/api/auth/password', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ current_password: current, new_password: newPassword }) });
        const payload = await response.json().catch(() => ({}));
        if (response.status === 401 && payload.message === 'Please sign in') await refresh();
        if (!response.ok) throw new Error(payload.message || 'Could not change password. Check your current password.');
        await refresh();
        if (wasForced) {
          const currentResponse = await apiFetch('/api/auth/me');
          const currentIdentity = currentResponse.ok ? await currentResponse.json() : null;
          if (!currentIdentity || currentIdentity.guest) {
            navigate('/login', { replace: true });
          } else {
            navigate(currentIdentity.role === 'MANAGER' ? '/manager' : currentIdentity.role === 'CURATOR' ? '/curator' : '/', { replace: true });
          }
        } else {
          setCurrent('');
          setNewPassword('');
          setSaved(payload.message || 'Password saved.');
        }
      } else {
        if (!password.length) throw new Error('Password cannot be empty.');
        if (password.length > 1024) throw new Error('Password must be 1024 characters or fewer.');
        const next = await login(username, password);
        navigate(next.must_change_password ? '/login' : next.role === 'MANAGER' ? '/manager' : next.role === 'CURATOR' ? '/curator' : '/');
      }
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Please try again.'); }
    finally { setBusy(false); }
  }
  if (setup && setupChecked && !setupAvailable) {
    return <section className="access-page"><Link to="/">← Return to scanner</Link>
      <h1>Setup unavailable</h1>
      <p>First-time setup works only on this computer before any staff account exists.</p>
      <p><Link to="/login">Go to staff sign in</Link></p>
      <p><Link to="/login">Use a recovery code instead</Link></p>
    </section>;
  }
  if (!setup && changePassword && identity?.guest) {
    return <section className="access-page"><Link to="/">← Return to scanner</Link>
      <h1>Change your password</h1>
      <p>Please sign in first to change your password.</p>
      <p><Link to="/login">Go to staff sign in</Link></p>
    </section>;
  }
  return <section className="access-page"><Link to="/">← Return to scanner</Link>
    <h1>{setup ? 'Create first manager' : recovering ? 'Reset your password' : changing ? 'Change your password' : 'Sign in'}</h1>
    <p>{setup ? 'This one-time setup works only on this computer.' :
      recovering ? 'Enter a one-time code from your manager. If you are the only manager, generate a code on this computer using the recovery command in the README.' :
      changing ? (identity?.must_change_password ? 'Please set a new password before continuing.' : 'Enter your current password and the new password you want to save.') :
      'Museum staff can sign in here. Visitors can scan without an account.'}</p>
    <form onSubmit={event => void submit(event)}>
      {!changing && <><label htmlFor="login-name">Username</label><input id="login-name" autoComplete="username" required value={username} onChange={e => setUsername(e.target.value)} /></>}
      {recovering ? <><label htmlFor="recovery-code">Recovery code</label><input id="recovery-code" autoComplete="one-time-code" required maxLength={128} value={recoveryCode} onChange={e => setRecoveryCode(e.target.value)} />
        <label htmlFor="recovery-password">New password</label><input id="recovery-password" type="password" autoComplete="new-password" required maxLength={1024} value={newPassword} onChange={e => setNewPassword(e.target.value)} />
        <label htmlFor="recovery-confirm">Confirm new password</label><input id="recovery-confirm" type="password" autoComplete="new-password" required maxLength={1024} value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} /></> :
      changing ? <><label htmlFor="current-password">Current password</label><input id="current-password" type="password" autoComplete="current-password" required maxLength={1024} value={current} onChange={e => setCurrent(e.target.value)} />
        <label htmlFor="new-password">New password</label><input id="new-password" type="password" autoComplete="new-password" required maxLength={1024} value={newPassword} onChange={e => setNewPassword(e.target.value)} /></> :
        <><label htmlFor="login-password">Password</label><input id="login-password" type="password" autoComplete={setup ? 'new-password' : 'current-password'} required maxLength={1024} value={password} onChange={e => setPassword(e.target.value)} /></>}
      <button type="submit" disabled={busy}>{busy ? 'Please wait…' : setup ? 'Create manager' : recovering ? 'Reset password' : changing ? 'Save new password' : 'Sign in'}</button>
    </form>
    {!setup && !changing && <button type="button" onClick={() => { setRecovering(!recovering); setError(''); setSaved(''); }}>{recovering ? 'Back to sign in' : 'Forgot password?'}</button>}
    {saved && <p role="status">{saved}</p>}
    {error && <p role="alert">{error}</p>}
    {!setup && !changing && setupAvailable && <p><Link to="/setup">Set up the first manager account</Link></p>}
  </section>;
}
