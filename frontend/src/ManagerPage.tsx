import { FormEvent, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { apiFetch, useAuth } from './auth';

type Item = Record<string, any>;
type Dashboard = { date_range: { from: string; to: string }; visitors_per_day: Item[]; scan_count: number;
  scan_feed: Item[]; top_questions: Item[]; questions_per_artifact: Item[]; failed_questions: Item[];
  unattended_artifacts: Item[]; new_documents: Item[]; upload_outcomes: Item[]; problem_reports: number;
  chatbot: Record<string, any> };
const tabs = ['Overview', 'Questions', 'Documents', 'Ask the dashboard', 'Reports', 'Users', 'Settings'] as const;

function DataTable({ items, columns, caption }: { items: Item[]; columns: [string, string][]; caption: string }) {
  return items.length ? <div className="table-wrap" tabIndex={0}><table><caption>{caption}</caption><thead><tr>{columns.map(([key, label]) => <th key={key} scope="col">{label}</th>)}</tr></thead>
    <tbody>{items.map((item, index) => <tr key={item.id || item.artifact_id || index}>{columns.map(([key]) => <td key={key}>{item[key] === null || item[key] === undefined ? '—' : String(item[key])}</td>)}</tr>)}</tbody></table></div> : <p>No data in this period.</p>;
}

function isoDate(offsetDays = 0) {
  const value = new Date(Date.now() + offsetDays * 86400000);
  return value.toISOString().slice(0, 10);
}

export default function ManagerPage() {
  const { identity, loading, refresh } = useAuth();
  const [tab, setTab] = useState<typeof tabs[number]>('Overview');
  const [period, setPeriod] = useState('7d');
  const [from, setFrom] = useState(''); const [to, setTo] = useState('');
  const [data, setData] = useState<Dashboard | null>(null);
  const [scanFeed, setScanFeed] = useState<Item[]>([]);
  const [liveScansAdded, setLiveScansAdded] = useState(0);
  const [error, setError] = useState('');
  const [updated, setUpdated] = useState('');
  const [ask, setAsk] = useState(''); const [answer, setAnswer] = useState<Item | null>(null);
  const [users, setUsers] = useState<Item[]>([]);
  const [recentLogins, setRecentLogins] = useState<Item[]>([]);
  const [tasks, setTasks] = useState<Item[]>([]);
  const [reports, setReports] = useState<Item[]>([]);
  const [settings, setSettings] = useState<Item | null>(null);
  const [newUser, setNewUser] = useState({ username: '', display_name: '', email: '', password: '', role: 'CURATOR' });
  const [resetUserId, setResetUserId] = useState<number | null>(null);
  const [resetPassword, setResetPassword] = useState('');
  const [docBusy, setDocBusy] = useState('');
  const [notice, setNotice] = useState('');
  const query = new URLSearchParams({ period, ...(period === 'custom' ? { from, to } : {}) });

  async function handleAuthStatus(status: number) {
    if (status === 401) await refresh();
  }

  async function loadDashboard() {
    if (period === 'custom' && (!from || !to)) return;
    try {
      const response = await apiFetch('/api/manager/dashboard?' + query);
      await handleAuthStatus(response.status);
      if (!response.ok) throw new Error('Dashboard unavailable');
      const next = await response.json() as Dashboard;
      setData(next); setScanFeed(next.scan_feed); setLiveScansAdded(0); setUpdated(new Date().toLocaleTimeString()); setError('');
    } catch { setError('The dashboard could not load. Check MySQL and try Refresh.'); }
  }
  async function loadExtra() {
    try {
      const [ur, rr, sr, tr] = await Promise.all([
        apiFetch('/api/manager/users'), apiFetch('/api/manager/reports'),
        apiFetch('/api/manager/settings'), apiFetch('/api/manager/tasks'),
      ]);
      for (const resp of [ur, rr, sr, tr]) await handleAuthStatus(resp.status);
      if (!ur.ok || !rr.ok || !sr.ok || !tr.ok) throw new Error('Manager data unavailable');
      const usersPayload = await ur.json();
      setUsers(usersPayload.items || []); setRecentLogins(usersPayload.recent_logins || []);
      setReports((await rr.json()).items || []);
      setTasks((await tr.json()).items || []);
      if (tab !== 'Settings') setSettings(await sr.json());
    } catch { setError('Some manager data is unavailable. Please retry.'); }
  }
  useEffect(() => { if (!loading && identity?.role === 'MANAGER') void loadDashboard(); }, [loading, identity?.role, period, from, to]);
  useEffect(() => { if (!loading && identity?.role === 'MANAGER') void loadExtra(); }, [loading, identity?.role]);
  useEffect(() => { if (loading || identity?.role !== 'MANAGER') return;
    const timer = window.setInterval(() => { void loadDashboard(); void loadExtra(); }, 30000);
    const feed = new EventSource('/api/manager/scans/stream');
    feed.addEventListener('scan', event => {
      try {
        const item = JSON.parse((event as MessageEvent).data);
        setScanFeed(old => {
          if (old.some(row => row.id === item.id)) return old;
          setLiveScansAdded(count => count + 1);
          return [item, ...old].slice(0, 30);
        });
      } catch { /* reconnect */ }
    });
    return () => { window.clearInterval(timer); feed.close(); };
  }, [loading, identity?.role, period, from, to]);
  if (loading) return <div role="status">Loading staff access…</div>;
  if (identity?.role !== 'MANAGER') return <section className="access-page"><h1>Manager access</h1><p>Sign in as a manager to view this dashboard.</p><Link to="/login">Sign in</Link></section>;
  async function post(url: string, body?: Item, method = 'POST') {
    const response = await apiFetch(url, { method, headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined });
    await handleAuthStatus(response.status);
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error((response.status < 500 && payload.message) ? String(payload.message) : 'The change could not be saved');
    }
    return response.json();
  }
  async function question(event: FormEvent) {
    event.preventDefault(); setNotice(''); setAnswer(null);
    try {
      const response = await apiFetch('/api/manager/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: ask }) });
      await handleAuthStatus(response.status);
      if (response.status === 503) { setNotice('Ask the dashboard needs one-time setup. On this PC, run powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\mysql_readonly_setup.ps1, then restart the app.'); return; }
      if (!response.ok) throw new Error('Dashboard question failed');
      setAnswer(await response.json());
    } catch { setNotice('Dashboard questions are temporarily unavailable. Please retry.'); }
  }
  async function createUser(event: FormEvent) {
    event.preventDefault(); setNotice('');
    try { await post('/api/manager/users', newUser); setNewUser({ username: '', display_name: '', email: '', password: '', role: 'CURATOR' }); await loadExtra(); setNotice('Account created. Ask the person to change their password on first sign-in.'); }
    catch (cause) { setNotice(cause instanceof Error ? cause.message : 'Could not create account. Check the username and password.'); }
  }
  async function updateUser(id: number, change: Item) {
    setNotice('');
    try { await post('/api/manager/users/' + id, change, 'PATCH'); await loadExtra(); setNotice('Account updated.'); }
    catch (cause) { setNotice(cause instanceof Error ? cause.message : 'Could not update account.'); }
  }
  async function submitResetPassword(event: FormEvent) {
    event.preventDefault();
    if (!resetUserId || resetPassword.length < 12) { setNotice('Temporary password must be at least 12 characters.'); return; }
    await updateUser(resetUserId, { password: resetPassword });
    setResetUserId(null); setResetPassword('');
  }
  async function updateDocument(id: string, action: string) {
    setDocBusy(id); setNotice('');
    try { await post('/api/curator/uploads/' + encodeURIComponent(id) + '/' + action); await loadDashboard(); setNotice('Document updated.'); }
    catch (cause) { setNotice(cause instanceof Error ? cause.message : 'Could not update this document.'); }
    finally { setDocBusy(''); }
  }
  async function updateReport(id: string, status: string, note: string, reply = false) {
    if (reply && !note.trim()) { setNotice('Write a resolution note before replying by email.'); return; }
    try { await post('/api/manager/reports/' + id, { status, resolution_note: note, reply }, 'PATCH'); await loadExtra(); setNotice('Report updated.'); }
    catch (cause) { setNotice(cause instanceof Error ? cause.message : 'Could not update report.'); }
  }
  async function saveSettings(event: FormEvent) {
    event.preventDefault();
    try { setSettings(await post('/api/manager/settings', settings || {}, 'PATCH')); window.dispatchEvent(new Event('museum-settings-changed')); setNotice('Settings saved.'); }
    catch (cause) { setNotice(cause instanceof Error ? cause.message : 'Settings could not be saved. Check the values.'); }
  }
  const maxVisitors = Math.max(1, ...(data?.visitors_per_day || []).map(row => Number(row.visitors)));
  const unattendedRows = (data?.unattended_artifacts || []).map(row => ({
    ...row,
    attention_status: row.needs_attention ? 'Needs attention' : 'OK',
  }));
  const exportUrl = (section: string) => '/api/manager/export?' + new URLSearchParams({ section, ...Object.fromEntries(query) });
  return <section className="staff-page manager-page"><div className="staff-heading"><div><Link to="/">← Scanner</Link><h1>Manager dashboard</h1><p>Live museum activity from local MySQL. Last updated {updated || '—'}.</p></div><button onClick={() => { void loadDashboard(); void loadExtra(); }}>Refresh</button></div>
    <nav className="staff-tabs" aria-label="Manager sections">{tabs.map(value => <button key={value} type="button" aria-current={tab === value ? 'page' : undefined} onClick={() => { setNotice(''); setTab(value); }}>{value}</button>)}</nav>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {(tab === 'Overview' || tab === 'Questions' || tab === 'Documents') && <div className="staff-filters"><label htmlFor="dashboard-period">Date range</label><select id="dashboard-period" value={period} onChange={e => { const next = e.target.value; setPeriod(next); if (next === 'custom' && (!from || !to)) { setFrom(isoDate(-6)); setTo(isoDate(0)); } }}><option value="today">Today</option><option value="7d">7 days</option><option value="30d">30 days</option><option value="custom">Custom</option></select>{period === 'custom' && <><label htmlFor="dashboard-from">From</label><input id="dashboard-from" type="date" value={from} onChange={e => setFrom(e.target.value)} /><label htmlFor="dashboard-to">To</label><input id="dashboard-to" type="date" value={to} onChange={e => setTo(e.target.value)} /></>}</div>}
    {tab === 'Overview' && data && <>
      <div className="metric-grid"><div><strong>{data.visitors_per_day.reduce((sum, row) => sum + Number(row.visitors), 0)}</strong><span>Visitor sessions</span></div><div><strong>{data.scan_count + liveScansAdded}</strong><span>Scans / artifact opens</span></div><div><strong>{data.chatbot.total}</strong><span>Questions</span></div><div><strong>{data.chatbot.refused}</strong><span>Refusals</span></div><div><strong>{data.problem_reports}</strong><span>Problem reports</span></div></div>
      <h2>Visitors per day</h2><div className="bar-chart" role="img" aria-label="Visitor trend; exact values are in the table below">{data.visitors_per_day.map(row => <div key={row.day}><span>{row.day}</span><div style={{ width: `${Math.max(2, 100 * Number(row.visitors) / maxVisitors)}%` }} /><strong>{row.visitors}</strong></div>)}</div>
      <DataTable caption="Visitors per day, exact values" items={data.visitors_per_day} columns={[["day","Day"],["visitors","Visitors"],["scans","Scans"]]} />
      <h2>Live scan feed</h2><p role="status">New scans appear here automatically.</p><DataTable caption="Recent scans and artifact opens" items={scanFeed} columns={[["created_at","Time"],["artifact_name","Artifact"],["artifact_id","ID"],["source","Source"]]} />
      <h2>Chatbot behaviour</h2><div className="metric-grid"><div><strong>{data.chatbot.answered} / {data.chatbot.refused}</strong><span>Answered / Refused</span></div><div><strong>{data.chatbot.roamed}{data.chatbot.roamed_rate !== null && data.chatbot.roamed_rate !== undefined ? ` (${data.chatbot.roamed_rate}%)` : ''}</strong><span>Roamed</span></div><div><strong>{data.chatbot.avg_faithfulness ?? 'N/A'}</strong><span>Average faithfulness</span></div><div><strong>{data.chatbot.avg_est_accuracy ?? 'N/A'}</strong><span>Estimated accuracy</span></div><div><strong>{data.chatbot.hallucination_flags ?? 0}</strong><span>Hallucination flags</span></div><div><strong>{data.chatbot.latency_p50_ms ?? 'N/A'} / {data.chatbot.latency_p95_ms ?? 'N/A'}</strong><span>Latency p50 / p95 ms</span></div><div><strong>{data.chatbot.cache_hits}{data.chatbot.cache_hit_rate !== null && data.chatbot.cache_hit_rate !== undefined ? ` (${data.chatbot.cache_hit_rate}%)` : ''}</strong><span>Cache hits</span></div><div><strong>{data.chatbot.thumbs_up ?? 0} / {data.chatbot.thumbs_down ?? 0}{data.chatbot.thumbs_ratio !== null && data.chatbot.thumbs_ratio !== undefined ? ` (${data.chatbot.thumbs_ratio}% +)` : ''}</strong><span>Thumbs up / down</span></div><div><strong>{data.chatbot.voice} / {data.chatbot.text}</strong><span>Voice / text</span></div></div>
      <DataTable caption="CRAG band distribution" items={Object.entries(data.chatbot.bands).map(([band,count]) => ({ band,count }))} columns={[["band","Band"],["count","Questions"]]} />
      <h2>Exhibits needing attention</h2><DataTable caption="Least visited exhibits" items={unattendedRows} columns={[["title","Artifact"],["scans","Scans"],["questions","Questions"],["last_scanned","Last scanned"],["attention_status","Status"]]} />
      <p className="staff-inline"><a href={exportUrl('visitors_per_day')}>Export visitors CSV</a> · <a href={exportUrl('scan_feed')}>Export scan feed CSV</a> · <a href={exportUrl('unattended_artifacts')}>Export unattended exhibits CSV</a></p>
    </>}
    {tab === 'Questions' && data && <><h2>Most asked questions</h2><DataTable caption="Grouped by similar wording within each artifact" items={data.top_questions} columns={[["question","Question"],["artifact_id","Artifact"],["count","Times"]]} />
      <h2>Most asked per artifact</h2><DataTable caption="Question volume by artifact" items={data.questions_per_artifact} columns={[["artifact_id","Artifact"],["count","Questions"]]} />
      <h2>Questions needing review</h2>{data.failed_questions.length ? <div className="table-wrap" tabIndex={0}><table><caption>Refused, low-faithfulness or down-voted questions</caption><thead><tr><th scope="col">Question</th><th scope="col">Artifact</th><th scope="col">Result</th><th scope="col">Actions</th></tr></thead><tbody>{data.failed_questions.map(row => <tr key={row.id}><td>{row.question}<small>{row.created_at}</small></td><td>{row.artifact_id}</td><td>{row.answer_status}, {row.crag_band || 'unknown'}{row.roamed ? ' · roamed' : ''}; faithfulness {row.faithfulness ?? 'N/A'}; thumbs down {row.thumbs_down}</td><td><button disabled={!!row.reviewed_at} onClick={() => void post('/api/manager/failed/' + row.id + '/review').then(loadDashboard).catch(() => setNotice('Could not mark reviewed.'))}>{row.reviewed_at ? 'Reviewed' : 'Mark reviewed'}</button><button onClick={() => void post('/api/manager/tasks', { qa_id: row.id, artifact_id: row.artifact_id, note: 'Add evidence about: ' + row.question.slice(0, 900) }).then(async () => { await loadExtra(); setNotice('Curator task created.'); }).catch(() => setNotice('Could not create task.'))}>Create curator task</button></td></tr>)}</tbody></table></div> : <p>No questions need review in this period.</p>}
      <h2>Curator tasks</h2><DataTable caption="Curator evidence tasks" items={tasks} columns={[["created_at","Created"],["artifact_id","Artifact"],["note","Note"],["status","Status"]]} />
      <p className="staff-inline"><a href={exportUrl('failed_questions')}>Export failed questions CSV</a> · <a href={exportUrl('top_questions')}>Export top questions CSV</a></p>
    </>}
    {tab === 'Documents' && data && <><h2>Recently added documents</h2><p><Link to="/curator">Open document management</Link> · <Link to="/add-document">Add document</Link></p>
      {data.new_documents.length ? <div className="table-wrap" tabIndex={0}><table><caption>New uploads with uploader, outcome and publication controls</caption><thead><tr><th scope="col">Added</th><th scope="col">File</th><th scope="col">Artifact</th><th scope="col">Added by</th><th scope="col">Outcome</th><th scope="col">Actions</th></tr></thead><tbody>
        {data.new_documents.map(row => <tr key={row.id}><td>{row.created_at}</td><td>{row.filename}</td><td>{row.artifact_id || '—'}{row.publication_state ? <small>{row.publication_state}</small> : null}</td><td>{row.uploader || 'Legacy upload'}</td><td>{row.status}{row.reason ? <small>{row.reason}</small> : null}</td><td>{row.artifact_id && row.artifact_id.startsWith('UPL-') && row.status === 'UNIQUE' ? <div className="staff-inline">{row.publication_state === 'published' && <Link to={'/artifact/' + encodeURIComponent(row.artifact_id)}>Open</Link>}<a href={'/api/curator/uploads/' + encodeURIComponent(row.artifact_id) + '/pdf'}>QR PDF</a>{row.publication_state !== 'published' && row.publication_state !== 'deleted' && <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'approve')}>Approve</button>}{row.publication_state === 'published' && <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'unpublish')}>Unpublish</button>}{row.publication_state === 'deleted' ? <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'restore')}>Restore</button> : <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'delete')}>Soft delete</button>}</div> : row.artifact_id ? <Link to={'/artifact/' + encodeURIComponent(row.artifact_id)}>Open</Link> : '—'}</td></tr>)}
      </tbody></table></div> : <p>No data in this period.</p>}
      <h2>Upload outcomes</h2><DataTable caption="Added, duplicate and rejected files" items={data.upload_outcomes} columns={[["status","Outcome"],["reason","Reason"],["count","Files"]]} />
      <p className="staff-inline"><a href={exportUrl('new_documents')}>Export new documents CSV</a> · <a href={exportUrl('upload_outcomes')}>Export upload outcomes CSV</a></p>
    </>}
    {tab === 'Ask the dashboard' && <><h2>Ask the dashboard</h2><p>Ask about visitor counts, least scanned exhibits, questions about a named artifact, failed questions, top questions, or upload outcomes. Every result comes from a shown SQL query.</p><form className="ask-form" onSubmit={event => void question(event)}><label htmlFor="dashboard-question">Your question</label><input id="dashboard-question" value={ask} onChange={e => setAsk(e.target.value)} maxLength={500} required placeholder="How many visitors last Tuesday?" /><button>Ask</button></form>{answer && <div role="status" className="answer-panel"><h3>{answer.answer}</h3>{answer.query && <><p>Date range: {answer.date_range?.from} to {answer.date_range?.to}</p><p>SQL query:</p><code>{answer.query}</code><p>Parameters: {answer.parameters?.length ? answer.parameters.join(', ') : 'None'}</p><DataTable caption="Exact SQL results" items={answer.rows || []} columns={answer.rows?.length ? Object.keys(answer.rows[0]).map(key => [key,key]) : []} /></>}</div>}</>}
    {tab === 'Reports' && <><h2>Problem reports inbox</h2>{reports.length ? reports.map(row => <ReportCard key={row.id} row={row} onSave={updateReport} />) : <p>No reports yet.</p>}</>}
    {tab === 'Users' && <><h2>User management</h2><form className="staff-form" onSubmit={event => void createUser(event)}><h3>Create account</h3><label htmlFor="new-username">Username</label><input id="new-username" required minLength={3} maxLength={80} pattern="[A-Za-z][A-Za-z0-9_.-]{2,79}" title="Start with a letter; 3-80 letters, numbers, dots, underscores, or hyphens" value={newUser.username} onChange={e => setNewUser({ ...newUser, username: e.target.value })} /><label htmlFor="new-display">Display name</label><input id="new-display" required value={newUser.display_name} onChange={e => setNewUser({ ...newUser, display_name: e.target.value })} /><label htmlFor="new-email">Email (optional)</label><input id="new-email" type="email" value={newUser.email} onChange={e => setNewUser({ ...newUser, email: e.target.value })} /><label htmlFor="new-role">Role</label><select id="new-role" value={newUser.role} onChange={e => setNewUser({ ...newUser, role: e.target.value })}><option>CURATOR</option><option>AUDIENCE</option><option>MANAGER</option></select><label htmlFor="new-user-password">Temporary password (12+ characters)</label><input id="new-user-password" type="password" minLength={12} required autoComplete="new-password" value={newUser.password} onChange={e => setNewUser({ ...newUser, password: e.target.value })} /><button>Create account</button></form>
      <div className="table-wrap" tabIndex={0}><table><caption>Accounts and status</caption><thead><tr><th scope="col">User</th><th scope="col">Role</th><th scope="col">Status</th><th scope="col">Last sign-in</th><th scope="col">Actions</th></tr></thead><tbody>{users.map(row => <tr key={row.id}><td>{row.display_name}<small>{row.username}</small></td><td>{row.role}</td><td>{row.is_active ? 'Active' : 'Disabled'}</td><td>{row.last_login_at || 'Never'}</td><td><div className="staff-inline"><select aria-label={'Role for ' + row.username} value={row.role} onChange={e => void updateUser(row.id, { role: e.target.value })}><option>MANAGER</option><option>CURATOR</option><option>AUDIENCE</option></select><button type="button" onClick={() => void updateUser(row.id, { is_active: !row.is_active })}>{row.is_active ? 'Disable' : 'Enable'}</button><button type="button" onClick={() => { setResetUserId(row.id); setResetPassword(''); }}>Reset password</button></div></td></tr>)}</tbody></table></div>
      {resetUserId !== null && <form className="staff-form" onSubmit={event => void submitResetPassword(event)}><h3>Set temporary password</h3><label htmlFor="reset-user-password">New temporary password (12+ characters)</label><input id="reset-user-password" type="password" minLength={12} required autoComplete="new-password" value={resetPassword} onChange={e => setResetPassword(e.target.value)} /><div className="staff-inline"><button type="submit">Save temporary password</button><button type="button" onClick={() => { setResetUserId(null); setResetPassword(''); }}>Cancel</button></div></form>}
      <h2>Recent sign-ins (audit log)</h2><DataTable caption="Recent login attempts and outcomes" items={recentLogins} columns={[["created_at","Time"],["target","Username"],["role","Role"],["result","Outcome"]]} />
    </>}
    {tab === 'Settings' && settings && <><h2>Site settings</h2><p>Passwords and SMTP credentials remain in the server configuration and do not appear here.</p><form className="staff-form" onSubmit={event => void saveSettings(event)}><label htmlFor="museum-name">Museum name</label><input id="museum-name" value={settings.museum_name || ''} onChange={e => setSettings({ ...settings, museum_name: e.target.value })} required /><label htmlFor="qr-base">QR base URL</label><input id="qr-base" value={settings.qr_base_url || ''} onChange={e => setSettings({ ...settings, qr_base_url: e.target.value })} required /><label htmlFor="upload-limit">Upload limit (MB)</label><input id="upload-limit" type="number" min={1} max={100} value={settings.upload_limit_mb} onChange={e => setSettings({ ...settings, upload_limit_mb: Number(e.target.value) })} /><label htmlFor="duplicate-sensitivity">Duplicate sensitivity</label><select id="duplicate-sensitivity" value={settings.duplicate_sensitivity} onChange={e => setSettings({ ...settings, duplicate_sensitivity: e.target.value })}><option>low</option><option>medium</option><option>high</option></select><label htmlFor="retention-days">Log retention (days)</label><input id="retention-days" type="number" min={30} max={3650} value={settings.retention_days} onChange={e => setSettings({ ...settings, retention_days: Number(e.target.value) })} /><label htmlFor="notify-email">Notification email</label><input id="notify-email" type="email" value={settings.notification_email || ''} onChange={e => setSettings({ ...settings, notification_email: e.target.value })} /><button>Save settings</button></form></>}
  </section>;
}

function ReportCard({ row, onSave }: { row: Item; onSave: (id: string, status: string, note: string, reply?: boolean) => Promise<void> }) {
  const [status, setStatus] = useState(row.status);
  const [note, setNote] = useState(row.resolution_note || '');
  return <article className="report-card"><h3>{row.category.replace(/_/g, ' ')}</h3><p>{row.message}</p><p><small>{row.created_at} · {row.name || 'Anonymous'} {row.email ? '· ' + row.email : ''}{row.page_url ? ' · Page: ' + row.page_url : ''}</small></p>{row.screenshot_path && <a href={'/api/manager/reports/' + row.id + '/screenshot'}>View screenshot</a>}<div className="staff-inline"><label htmlFor={'report-status-' + row.id}>Status</label><select id={'report-status-' + row.id} value={status} onChange={e => setStatus(e.target.value)}><option value="new">New</option><option value="in_progress">In progress</option><option value="resolved">Resolved</option></select><label htmlFor={'report-note-' + row.id}>Resolution note</label><textarea id={'report-note-' + row.id} value={note} onChange={e => setNote(e.target.value)} maxLength={4000} /><button onClick={() => void onSave(row.id, status, note)}>Save</button>{row.email && <button onClick={() => void onSave(row.id, status, note, true)}>Save and reply by email</button>}</div></article>;
}
