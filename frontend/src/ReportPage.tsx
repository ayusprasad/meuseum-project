import { FormEvent, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { apiFetch } from './auth';
import './report.css';

export default function ReportPage() {
  const [searchParams] = useSearchParams();
  const fromPath = searchParams.get('from') || '';
  const [category, setCategory] = useState('incorrect_answer');
  const [message, setMessage] = useState('');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [screenshot, setScreenshot] = useState<File | null>(null);
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setStatus('');
    const form = new FormData();
    form.append('category', category); form.append('message', message); form.append('name', name);
    form.append('email', email); form.append('page_url', window.location.origin + (fromPath || window.location.pathname));
    if (screenshot) form.append('screenshot', screenshot);
    try {
      const response = await apiFetch('/api/reports', { method: 'POST', body: form });
      if (!response.ok) throw new Error('Could not send report');
      setStatus('Thank you. Your report is in the museum manager’s inbox.');
      setMessage(''); setScreenshot(null);
    } catch { setStatus('Your report could not be saved. Please try again.'); }
    finally { setBusy(false); }
  }
  return <section className="access-page visitor-report-page"><Link to="/">← Return to scanner</Link><h1>Report a problem</h1>
    <p>Tell museum staff what went wrong. Name and email are optional.</p>
    <form onSubmit={event => void submit(event)}>
      <label htmlFor="report-category">What happened?</label>
      <select id="report-category" value={category} onChange={e => setCategory(e.target.value)}>
        <option value="incorrect_answer">An answer looks wrong</option><option value="broken_qr">QR code does not work</option>
        <option value="accessibility">Accessibility issue</option><option value="upload">Document issue</option><option value="other">Something else</option>
      </select>
      <label htmlFor="report-message">Describe the problem</label>
      <textarea id="report-message" minLength={10} maxLength={4000} required value={message} onChange={e => setMessage(e.target.value)} />
      <label htmlFor="report-name">Your name (optional)</label><input id="report-name" name="name" autoComplete="name" maxLength={160} value={name} onChange={e => setName(e.target.value)} />
      <label htmlFor="report-email">Email for a reply (optional)</label><input id="report-email" name="email" type="email" autoComplete="email" maxLength={255} value={email} onChange={e => setEmail(e.target.value)} />
      <label htmlFor="report-screenshot">Screenshot (optional, under 2 MB)</label><input id="report-screenshot" type="file" accept="image/png,image/jpeg,image/webp" onChange={e => setScreenshot(e.target.files?.[0] || null)} />
      <button disabled={busy} type="submit">{busy ? 'Sending…' : 'Send report'}</button>
    </form>{status && <p role="status">{status}</p>}
  </section>;
}
