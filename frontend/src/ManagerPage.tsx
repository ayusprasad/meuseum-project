import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiFetch, useAuth } from './auth';
import './staff.css';

type Item = Record<string, any>;
type DashboardAskArtifact = {
  artifact_id: string;
  artifact_no: string;
  accession_no?: string | null;
  name: string;
  value?: string | number | null;
  unit?: string | null;
  value_parse_confidence?: number;
  facts?: Record<string, unknown>;
  summary?: string | null;
  source_pdf?: string | null;
  source_page?: number | null;
  image_url?: string | null;
  page_url?: string | null;
  usage?: { scans?: number; questions?: number; avg_faithfulness?: number | null } | null;
};
type DashboardAskResponse = Item & {
  status?: 'answered' | 'unsupported' | 'needs_clarification' | 'error';
  request_id?: string;
  interpretation?: { intent?: string; metric?: string; label?: string; confidence?: number };
  artifacts?: DashboardAskArtifact[];
  table?: Item[];
  coverage?: { available?: number | null; total?: number | null; note?: string | null };
  alternatives?: { label: string; question: string; available?: boolean }[];
  suggestions?: string[];
  evidence?: { sql?: string | null; params?: unknown[]; row_count?: number; data_as_of?: string | null; sources?: { name: string }[] };
};
type TodayCounters = { visitors: number; scans: number; questions: number };
type AskStatus = { status: 'ready' | 'not_configured' | 'connection_failed'; ready: boolean; message: string };
type Dashboard = {
  public_base_url?: string;
  date_range: { from: string; to: string };
  today_counters?: TodayCounters;
  visitors_per_day: Item[];
  scan_count: number;
  scan_feed: Item[];
  recent_questions?: Item[];
  top_questions: Item[];
  questions_per_artifact: Item[];
  failed_questions: Item[];
  unattended_artifacts: Item[];
  new_documents: Item[];
  upload_outcomes: Item[];
  problem_reports: number;
  chatbot: Record<string, any>;
};

const tabs = ['Overview', 'Questions', 'Documents', 'Ask the dashboard', 'Reports', 'Users'] as const;

function DataTable({ items, columns, caption }: { items: Item[]; columns: [string, string][]; caption: string }) {
  return items.length ? (
    <div className="table-wrap" role="region" aria-label={caption} tabIndex={0}>
      <table>
        <caption>{caption}</caption>
        <thead>
          <tr>{columns.map(([key, label]) => <th key={key} scope="col">{label}</th>)}</tr>
        </thead>
        <tbody>
          {items.map((item, index) => (
            <tr key={item.id || item.artifact_id || index} aria-label={columns.map(([key, label]) => `${label}: ${formatCell(key, item[key])}`).join(', ')}>
              {columns.map(([key]) => (
                <td key={key}>
                  {formatCell(key, item[key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <p>No data yet.</p>
  );
}

function formatCell(key: string, value: unknown) {
  if (value === null || value === undefined || value === '') return '—';
  if (/(created_at|last_scanned|last_login_at|updated_at|uploaded_at)$/i.test(key)) {
    const date = new Date(String(value));
    if (!Number.isNaN(date.getTime())) {
      return new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
    }
  }
  return String(value);
}

function isoDate(offsetDays = 0) {
  const value = new Date(Date.now() + offsetDays * 86400000);
  return value.toISOString().slice(0, 10);
}

function csvCell(value: unknown) {
  let text = value === null || value === undefined ? '' : String(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}

function exportDashboardCSV(rows: Item[]) {
  if (!rows.length) return;
  const columns = Object.keys(rows[0]);
  const csv = [columns.map(csvCell).join(','), ...rows.map((row) => columns.map((key) => csvCell(row[key])).join(','))].join('\r\n');
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = 'dashboard-answer.csv';
  anchor.click();
  URL.revokeObjectURL(url);
}

export default function ManagerPage() {
  const { identity, loading, refresh } = useAuth();
  const navigate = useNavigate();
  const [tab, setTab] = useState<typeof tabs[number]>('Overview');
  const [menuOpen, setMenuOpen] = useState(false);
  const drawerRef = useRef<HTMLDialogElement>(null);
  const drawerTriggerRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const dialog = drawerRef.current;
    if (!dialog) return;
    if (menuOpen && !dialog.open) {
      dialog.showModal();
      dialog.querySelector<HTMLButtonElement>('[data-manager-tab]')?.focus();
    } else if (!menuOpen && dialog.open) {
      dialog.close();
      drawerTriggerRef.current?.focus();
    }
  }, [menuOpen]);
  const [period, setPeriod] = useState('7d');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [data, setData] = useState<Dashboard | null>(null);
  const [scanFeed, setScanFeed] = useState<Item[]>([]);
  const [qaFeed, setQaFeed] = useState<Item[]>([]);
  const [todayCounters, setTodayCounters] = useState<TodayCounters>({ visitors: 0, scans: 0, questions: 0 });
  const [liveScansAdded, setLiveScansAdded] = useState(0);
  const [liveQaAdded, setLiveQaAdded] = useState(0);
  const [feedState, setFeedState] = useState<'connecting' | 'live' | 'reconnecting'>('connecting');
  const [error, setError] = useState('');
  const [updated, setUpdated] = useState('');
  const [ask, setAsk] = useState('');
  const [answer, setAnswer] = useState<DashboardAskResponse | null>(null);
  const [askBusy, setAskBusy] = useState(false);
  const [askStatus, setAskStatus] = useState<AskStatus | null>(null);
  const [users, setUsers] = useState<Item[]>([]);
  const [recentLogins, setRecentLogins] = useState<Item[]>([]);
  const [tasks, setTasks] = useState<Item[]>([]);
  const [reports, setReports] = useState<Item[]>([]);
  const [newUser, setNewUser] = useState({ username: '', display_name: '', email: '', password: '', role: 'CURATOR' });
  const [resetUserId, setResetUserId] = useState<number | null>(null);
  const [resetPassword, setResetPassword] = useState('');
  const [issuedRecovery, setIssuedRecovery] = useState<{ username: string; code: string } | null>(null);
  const [docBusy, setDocBusy] = useState('');
  const [notice, setNotice] = useState('');

  const queryString = new URLSearchParams({ period, ...(period === 'custom' ? { from, to } : {}) }).toString();
  const hadStreamDrop = useRef(false);
  const refreshRef = useRef(refresh);
  const loadDashboardRef = useRef(async () => {});

  const handleAuthStatus = useCallback(async (status: number) => {
    if (status === 401) await refreshRef.current();
  }, []);

  const loadDashboard = useCallback(async () => {
    if (period === 'custom' && (!from || !to)) return;
    try {
      const response = await apiFetch('/api/manager/dashboard?' + queryString);
      await handleAuthStatus(response.status);
      if (!response.ok) throw new Error('Dashboard unavailable');
      const next = (await response.json()) as Dashboard;
      setData(next);
      setScanFeed(next.scan_feed || []);
      setQaFeed(next.recent_questions || []);
      if (next.today_counters) setTodayCounters(next.today_counters);
      setLiveScansAdded(0);
      setLiveQaAdded(0);
      setUpdated(new Date().toLocaleTimeString());
      setError('');
    } catch {
      setError('The dashboard could not load. Check MySQL and try Refresh.');
    }
  }, [period, from, to, queryString, handleAuthStatus]);

  refreshRef.current = refresh;
  loadDashboardRef.current = loadDashboard;

  const loadAskStatus = useCallback(async () => {
    try {
      const response = await apiFetch('/api/manager/ask/status');
      await handleAuthStatus(response.status);
      if (response.ok) {
        setAskStatus((await response.json()) as AskStatus);
      }
    } catch {
      /* checked lazily again when asking */
    }
  }, [handleAuthStatus]);

  const loadExtra = useCallback(async () => {
    try {
      const [ur, rr, tr] = await Promise.all([
        apiFetch('/api/manager/users'),
        apiFetch('/api/manager/reports'),
        apiFetch('/api/manager/tasks'),
      ]);
      for (const resp of [ur, rr, tr]) await handleAuthStatus(resp.status);
      if (!ur.ok || !rr.ok || !tr.ok) throw new Error('Manager data unavailable');
      const usersPayload = await ur.json();
      setUsers(usersPayload.items || []);
      setRecentLogins(usersPayload.recent_logins || []);
      setReports((await rr.json()).items || []);
      setTasks((await tr.json()).items || []);
    } catch {
      setError('Some manager data is unavailable. Please retry.');
    }
  }, [handleAuthStatus]);

  useEffect(() => {
    if (!loading && identity?.role === 'MANAGER') void loadDashboard();
  }, [loading, identity?.role, loadDashboard]);

  useEffect(() => {
    if (!loading && identity?.role === 'MANAGER') {
      void loadExtra();
      void loadAskStatus();
    }
  }, [loading, identity?.role, loadExtra, loadAskStatus]);

  useEffect(() => {
    if (loading || identity?.role !== 'MANAGER') return;
    const timer = window.setInterval(() => {
      void loadDashboard();
      void loadExtra();
    }, 30000);
    return () => window.clearInterval(timer);
  }, [loading, identity?.role, loadDashboard, loadExtra]);

  useEffect(() => {
    if (loading || identity?.role !== 'MANAGER') return;
    let active = true;
    let feed: EventSource | null = null;
    let disconnectTimer: number | null = null;

    const markInterrupted = () => {
      if (disconnectTimer !== null) return;
      hadStreamDrop.current = true;
      // Brief network gaps should not make the dashboard flash Reconnecting.
      disconnectTimer = window.setTimeout(() => {
        disconnectTimer = null;
        if (active) setFeedState('reconnecting');
      }, 5000);
    };

    const connect = () => {
      if (!active) return;
      setFeedState(hadStreamDrop.current ? 'reconnecting' : 'connecting');
      feed = new EventSource('/api/manager/scans/stream');
      feed.onopen = () => {
        if (!active) return;
        const wasDropped = hadStreamDrop.current;
        hadStreamDrop.current = false;
        if (disconnectTimer !== null) {
          window.clearTimeout(disconnectTimer);
          disconnectTimer = null;
        }
        setFeedState('live');
        if (wasDropped) void loadDashboardRef.current();
      };
      feed.addEventListener('scan', (event) => {
        try {
          const item = JSON.parse((event as MessageEvent).data);
          if (item.today_counters) setTodayCounters(item.today_counters);
          setScanFeed((old) => {
            if (old.some((row) => row.id === item.id)) return old;
            setLiveScansAdded((count) => count + 1);
            return [item, ...old].slice(0, 30);
          });
        } catch {
          /* ignore malformed event */
        }
      });
      feed.addEventListener('qa', (event) => {
        try {
          const item = JSON.parse((event as MessageEvent).data);
          if (item.today_counters) setTodayCounters(item.today_counters);
          setQaFeed((old) => {
            if (old.some((row) => row.id === item.id)) return old;
            setLiveQaAdded((count) => count + 1);
            return [item, ...old].slice(0, 30);
          });
        } catch {
          /* ignore malformed event */
        }
      });
      feed.addEventListener('documents', () => {
        if (active) void loadDashboardRef.current();
      });
      feed.addEventListener('status', (event) => {
        try {
          const status = JSON.parse((event as MessageEvent).data) as { connected?: boolean };
          if (status.connected === false) markInterrupted();
          if (status.connected === true && active) {
            if (disconnectTimer !== null) window.clearTimeout(disconnectTimer);
            disconnectTimer = null;
            hadStreamDrop.current = false;
            setFeedState('live');
            void loadDashboardRef.current();
          }
        } catch {
          /* ignore malformed status */
        }
      });
      feed.onerror = () => {
        if (!active) return;
        markInterrupted();
        // EventSource retries the same stream automatically; closing it here
        // created extra requests and made short interruptions look permanent.
      };
    };

    connect();
    return () => {
      active = false;
      if (disconnectTimer !== null) window.clearTimeout(disconnectTimer);
      feed?.close();
    };
  }, [loading, identity?.role]);

  if (loading) return <div role="status">Loading staff access…</div>;
  if (identity?.role !== 'MANAGER') {
    return (
      <section className="access-page">
        <h1>Manager access</h1>
        <p>Sign in as a manager to view this dashboard.</p>
        <Link to="/login">Sign in</Link>
      </section>
    );
  }

  async function post(url: string, body?: Item, method = 'POST') {
    const response = await apiFetch(url, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    await handleAuthStatus(response.status);
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error((response.status < 500 && (payload.message || payload.detail)) ? String(payload.message || payload.detail) : 'The change could not be saved');
    }
    return response.json();
  }

  async function requestDashboardAnswer(questionText: string) {
    setNotice('');
    setAnswer(null);
    setAskBusy(true);
    try {
      const response = await apiFetch('/api/manager/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: questionText }),
      });
      await handleAuthStatus(response.status);
      if (response.status === 429) {
        const payload = await response.json().catch(() => ({}));
        setNotice(String(payload.detail || payload.message || 'Please wait before asking another dashboard question.'));
        return;
      }
      if (response.status === 503) {
        const payload = await response.json().catch(() => ({}));
        const msg = String(payload.message || payload.detail || '');
        if (msg.includes('not configured')) {
          setAskStatus({
            status: 'not_configured',
            ready: false,
            message: 'Ask the dashboard needs one-time setup. On this PC, run powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\mysql_readonly_setup.ps1',
          });
          setNotice('Ask the dashboard needs one-time setup. On this PC, run powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\mysql_readonly_setup.ps1');
        } else {
          setAskStatus({ status: 'connection_failed', ready: false, message: msg || 'Read-only SQL connection failed.' });
          setNotice(msg || 'Read-only SQL connection failed. Check MySQL and retry.');
        }
        return;
      }
      if (!response.ok) throw new Error('Dashboard question failed');
      const payload = await response.json();
      setAskStatus({ status: 'ready', ready: true, message: 'Connected with read-only analytics views.' });
      setAnswer(payload);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Dashboard questions are temporarily unavailable. Please retry.');
    } finally {
      setAskBusy(false);
    }
  }

  async function question(event: FormEvent) {
    event.preventDefault();
    await requestDashboardAnswer(ask.trim());
  }

  async function createUser(event: FormEvent) {
    event.preventDefault();
    setNotice('');
    if (!newUser.password.length) {
      setNotice('Password cannot be empty.');
      return;
    }
    if (newUser.password.length > 1024) {
      setNotice('Password must be 1024 characters or fewer.');
      return;
    }
    try {
      const created = await post('/api/manager/users', newUser);
      setNewUser({ username: '', display_name: '', email: '', password: '', role: 'CURATOR' });
      await loadExtra();
      setNotice(
        created?.must_change_password
          ? 'Account created. Ask the person to change their password on first sign-in.'
          : 'Account created.'
      );
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : 'Could not create account. Check the username and password.');
    }
  }

  async function updateUser(id: number, change: Item) {
    setNotice('');
    try {
      await post('/api/manager/users/' + id, change, 'PATCH');
      await loadExtra();
      setNotice('Account updated.');
      return true;
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : 'Could not update account.');
      return false;
    }
  }

  async function submitResetPassword(event: FormEvent) {
    event.preventDefault();
    if (!resetUserId || !resetPassword.length) {
      setNotice('Password cannot be empty.');
      return;
    }
    if (resetPassword.length > 1024) {
      setNotice('Password must be 1024 characters or fewer.');
      return;
    }
    if (await updateUser(resetUserId, { password: resetPassword })) {
      setResetUserId(null);
      setResetPassword('');
      setIssuedRecovery(null);
      setNotice('Password saved. The staff member can now sign in with the new password.');
      if (resetUserId === identity?.id) {
        await refresh();
        navigate('/login');
      }
    }
  }

  async function issueRecoveryCode(id: number, username: string) {
    setIssuedRecovery(null);
    setNotice('');
    try {
      const result = await post('/api/manager/users/' + id + '/recovery-code');
      setIssuedRecovery({ username, code: String(result.code) });
      setNotice('Give this one-time code to the staff member securely. It expires in 15 minutes.');
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : 'Could not issue recovery code.');
    }
  }

  async function updateDocument(id: string, action: string) {
    setDocBusy(id);
    setNotice('');
    try {
      await post('/api/curator/uploads/' + encodeURIComponent(id) + '/' + action);
      await loadDashboard();
      setNotice('Document updated.');
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : 'Could not update this document.');
    } finally {
      setDocBusy('');
    }
  }

  async function updateReport(id: string, status: string, note: string, reply = false) {
    if (reply && !note.trim()) {
      setNotice('Write a resolution note before replying by email.');
      return;
    }
    try {
      await post('/api/manager/reports/' + id, { status, resolution_note: note, reply }, 'PATCH');
      await loadExtra();
      setNotice('Report updated.');
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : 'Could not update report.');
    }
  }

  const maxVisitors = Math.max(1, ...(data?.visitors_per_day || []).map((row) => Number(row.visitors)));
  const unattendedRows = (data?.unattended_artifacts || []).map((row) => ({
    ...row,
    attention_status: row.needs_attention ? 'Needs attention' : 'OK',
  }));
  const exportUrl = (section: string) =>
    '/api/manager/export?' + new URLSearchParams({ section, ...Object.fromEntries(new URLSearchParams(queryString)) });
  const selectTab = (value: typeof tabs[number]) => {
    setNotice('');
    setTab(value);
    setMenuOpen(false);
    if (value === 'Ask the dashboard') void loadAskStatus();
  };
  const renderTabButtons = () => tabs.map((value) => (
    <button
      key={value}
      type="button"
      data-manager-tab
      aria-current={tab === value ? 'page' : undefined}
      onKeyDown={(event) => {
        const keys = ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End'];
        if (!keys.includes(event.key)) return;
        const buttons = Array.from(event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[data-manager-tab]') || []);
        const index = buttons.indexOf(event.currentTarget);
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
          : (index + (event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length;
        event.preventDefault();
        buttons[next]?.focus();
      }}
      onClick={() => selectTab(value)}
    >
      {value}
    </button>
  ));

  return (
    <section className="staff-page manager-page">
      <div className="staff-heading">
        <div>
          <Link to="/">← Scanner</Link>
          <h1>Manager dashboard</h1>
          <p>
            Live museum activity from local MySQL. Last updated {updated || '—'} · Stream:{' '}
            <strong>{feedState === 'live' ? 'Live' : feedState === 'reconnecting' ? 'Reconnecting…' : 'Connecting…'}</strong>
          </p>
        </div>
        <button onClick={() => { void loadDashboard(); void loadExtra(); void loadAskStatus(); }}>Refresh</button>
      </div>

      <button ref={drawerTriggerRef} className="manager-menu-toggle" type="button" aria-label={`Open manager sections: ${tab}`} aria-haspopup="dialog" aria-expanded={menuOpen} aria-controls="manager-mobile-drawer" onClick={() => setMenuOpen(value => !value)}>
        <span aria-hidden="true">☰</span> {tab}
      </button>
      <dialog
        ref={drawerRef}
        id="manager-mobile-drawer"
        className="manager-mobile-drawer"
        aria-label="Manager sections"
        onCancel={(event) => { event.preventDefault(); setMenuOpen(false); }}
        onClose={() => { setMenuOpen(false); drawerTriggerRef.current?.focus(); }}
        onClick={(event) => { if (event.target === event.currentTarget) setMenuOpen(false); }}
      >
        <div className="manager-mobile-drawer-head">
          <strong>Manager sections</strong>
          <button type="button" aria-label="Close manager sections" onClick={() => setMenuOpen(false)}>×</button>
        </div>
        <nav aria-label="Manager sections">{renderTabButtons()}</nav>
      </dialog>

      <div className="manager-dashboard-layout">
        <aside className="manager-sidebar" aria-label="Dashboard navigation">
          <nav id="manager-sections" className="manager-desktop-nav" aria-label="Manager sections">{renderTabButtons()}</nav>
        </aside>
        <div className="manager-dashboard-main">
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      {(tab === 'Overview' || tab === 'Questions' || tab === 'Documents') && (
        <div className="staff-filters">
          <label htmlFor="dashboard-period">Date range</label>
          <select
            id="dashboard-period"
            value={period}
            onChange={(e) => {
              const next = e.target.value;
              setPeriod(next);
              if (next === 'custom' && (!from || !to)) {
                setFrom(isoDate(-6));
                setTo(isoDate(0));
              }
            }}
          >
            <option value="today">Today</option>
            <option value="7d">7 days</option>
            <option value="30d">30 days</option>
            <option value="custom">Custom</option>
          </select>
          {period === 'custom' && (
            <>
              <label htmlFor="dashboard-from">From</label>
              <input id="dashboard-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
              <label htmlFor="dashboard-to">To</label>
              <input id="dashboard-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
            </>
          )}
        </div>
      )}

      {tab === 'Overview' && data && (
        <>
          <h2>Today live</h2>
          <div className="metric-grid" aria-label="Live today counters">
            <div><strong>{todayCounters.visitors}</strong><span>Visitors today</span></div>
            <div><strong>{todayCounters.scans}</strong><span>Scans today</span></div>
            <div><strong>{todayCounters.questions}</strong><span>Questions today</span></div>
          </div>

          <h2>Period totals ({data.date_range.from} to {data.date_range.to})</h2>
          <div className="metric-grid">
            <div><strong>{data.visitors_per_day.reduce((sum, row) => sum + Number(row.visitors), 0)}</strong><span>Visitor sessions</span></div>
            <div><strong>{data.scan_count + liveScansAdded}</strong><span>Scans / artifact opens</span></div>
            <div><strong>{Number(data.chatbot.total || 0) + liveQaAdded}</strong><span>Questions</span></div>
            <div><strong>{data.chatbot.refused}</strong><span>Refusals</span></div>
            <div><strong>{data.problem_reports}</strong><span>Problem reports</span></div>
          </div>

          <h2>Visitors per day</h2>
          {data.visitors_per_day.length ? (
            <div className="bar-chart" role="img" aria-label="Visitor trend; exact values are in the table below">
              {data.visitors_per_day.map((row) => (
                <div key={row.day}>
                  <span>{row.day}</span>
                  <div style={{ width: `${Math.max(2, 100 * Number(row.visitors) / maxVisitors)}%` }} />
                  <strong>{row.visitors}</strong>
                </div>
              ))}
            </div>
          ) : (
            <p>No data yet.</p>
          )}
          <DataTable
            caption="Visitors per day, exact values"
            items={data.visitors_per_day}
            columns={[['day', 'Day'], ['visitors', 'Visitors'], ['scans', 'Scans']]}
          />

          <h2>Live scan feed</h2>
          <p role="status">New scans appear here automatically.</p>
          <DataTable
            caption="Recent scans and artifact opens"
            items={scanFeed}
            columns={[['created_at', 'Time'], ['artifact_name', 'Artifact'], ['artifact_id', 'ID'], ['source', 'Source']]}
          />

          <h2>Live questions &amp; answers</h2>
          <p role="status">Latest visitor questions and chatbot replies appear here automatically.</p>
          <DataTable
            caption="Recent visitor questions and answers"
            items={qaFeed}
            columns={[
              ['created_at', 'Time'],
              ['artifact_name', 'Artifact'],
              ['question', 'Question'],
              ['answer', 'Answer given'],
              ['answer_status', 'Status'],
            ]}
          />

          <h2>Chatbot behaviour</h2>
          <div className="metric-grid">
            <div><strong>{data.chatbot.answered} / {data.chatbot.refused}</strong><span>Answered / Refused</span></div>
            <div><strong>{data.chatbot.roamed}{data.chatbot.roamed_rate !== null && data.chatbot.roamed_rate !== undefined ? ` (${data.chatbot.roamed_rate}%)` : ''}</strong><span>Roamed</span></div>
            <div><strong>{data.chatbot.avg_faithfulness ?? 'N/A'}</strong><span>Average faithfulness</span></div>
            <div><strong>{data.chatbot.avg_est_accuracy ?? 'N/A'}</strong><span>Estimated accuracy</span></div>
            <div><strong>{data.chatbot.hallucination_flags ?? 0}</strong><span>Hallucination flags</span></div>
            <div><strong>{data.chatbot.latency_p50_ms ?? 'N/A'} / {data.chatbot.latency_p95_ms ?? 'N/A'}</strong><span>Latency p50 / p95 ms</span></div>
            <div><strong>{data.chatbot.cache_hits}{data.chatbot.cache_hit_rate !== null && data.chatbot.cache_hit_rate !== undefined ? ` (${data.chatbot.cache_hit_rate}%)` : ''}</strong><span>Cache hits</span></div>
            <div><strong>{data.chatbot.thumbs_up ?? 0} / {data.chatbot.thumbs_down ?? 0}{data.chatbot.thumbs_ratio !== null && data.chatbot.thumbs_ratio !== undefined ? ` (${data.chatbot.thumbs_ratio}% +)` : ''}</strong><span>Thumbs up / down</span></div>
            <div><strong>{data.chatbot.voice} / {data.chatbot.text}</strong><span>Voice / text</span></div>
          </div>
          <DataTable
            caption="CRAG band distribution"
            items={Object.entries(data.chatbot.bands || {}).map(([band, count]) => ({ band, count }))}
            columns={[['band', 'Band'], ['count', 'Questions']]}
          />

          <h2>Exhibits needing attention</h2>
          <DataTable
            caption="Least visited exhibits"
            items={unattendedRows}
            columns={[['title', 'Artifact'], ['scans', 'Scans'], ['questions', 'Questions'], ['last_scanned', 'Last scanned'], ['attention_status', 'Status']]}
          />
          <p className="staff-inline">
            <a href={exportUrl('visitors_per_day')}>Export visitors CSV</a> ·{' '}
            <a href={exportUrl('scan_feed')}>Export scan feed CSV</a> ·{' '}
            <a href={exportUrl('recent_questions')}>Export questions &amp; answers CSV</a> ·{' '}
            <a href={exportUrl('unattended_artifacts')}>Export unattended exhibits CSV</a>
          </p>
        </>
      )}

      {tab === 'Questions' && data && (
        <>
          <h2>Most asked questions</h2>
          <DataTable
            caption="Grouped by similar wording within each artifact"
            items={data.top_questions}
            columns={[['question', 'Question'], ['artifact_id', 'Artifact'], ['count', 'Times']]}
          />
          <h2>Most asked per artifact</h2>
          <DataTable
            caption="Question volume by artifact"
            items={data.questions_per_artifact}
            columns={[['artifact_id', 'Artifact'], ['count', 'Questions']]}
          />
          <h2>Questions needing review</h2>
          {data.failed_questions.length ? (
            <div className="table-wrap" tabIndex={0}>
              <table>
                <caption>Refused, low-faithfulness or down-voted questions</caption>
                <thead>
                  <tr>
                    <th scope="col">Question</th>
                    <th scope="col">Artifact</th>
                    <th scope="col">Result</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {data.failed_questions.map((row) => (
                    <tr key={row.id} aria-label={`${row.question}, artifact ${row.artifact_id}, ${row.answer_status}`}>
                      <td>{row.question}<small>{formatCell('created_at', row.created_at)}</small></td>
                      <td>{row.artifact_id}</td>
                      <td>
                        {row.answer_status}, {row.crag_band || 'unknown'}{row.roamed ? ' · roamed' : ''}; faithfulness{' '}
                        {row.faithfulness ?? 'N/A'}; thumbs down {row.thumbs_down}
                      </td>
                      <td>
                        <button
                          aria-label={`${row.reviewed_at ? 'Reviewed' : 'Mark reviewed'} question for ${row.artifact_id}`}
                          disabled={!!row.reviewed_at}
                          onClick={() =>
                            void post('/api/manager/failed/' + row.id + '/review')
                              .then(loadDashboard)
                              .catch(() => setNotice('Could not mark reviewed.'))
                          }
                        >
                          {row.reviewed_at ? 'Reviewed' : 'Mark reviewed'}
                        </button>
                        <button
                          aria-label={`Create curator task for ${row.artifact_id}`}
                          onClick={() =>
                            void post('/api/manager/tasks', {
                              qa_id: row.id,
                              artifact_id: row.artifact_id,
                              note: 'Add evidence about: ' + row.question.slice(0, 900),
                            })
                              .then(async () => {
                                await loadExtra();
                                setNotice('Curator task created.');
                              })
                              .catch(() => setNotice('Could not create task.'))
                          }
                        >
                          Create curator task
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p>No data yet.</p>
          )}
          <h2>Curator tasks</h2>
          <DataTable
            caption="Curator evidence tasks"
            items={tasks}
            columns={[['created_at', 'Created'], ['artifact_id', 'Artifact'], ['note', 'Note'], ['status', 'Status']]}
          />
          <p className="staff-inline">
            <a href={exportUrl('failed_questions')}>Export failed questions CSV</a> ·{' '}
            <a href={exportUrl('top_questions')}>Export top questions CSV</a>
          </p>
        </>
      )}

      {tab === 'Documents' && data && (
        <>
          <h2>Recently added documents</h2>
          <p><Link to="/curator">Open document management</Link> · <Link to="/add-document">Add document</Link></p>
          {data.public_base_url && (
            <p className="staff-note">
              Configured QR base URL (<code>.env</code>): <code>{data.public_base_url}</code>
            </p>
          )}
          {data.new_documents.length ? (
            <div className="table-wrap" tabIndex={0}>
              <table>
                <caption>New uploads with uploader, outcome and publication controls</caption>
                <thead>
                  <tr>
                    <th scope="col">Added</th>
                    <th scope="col">File</th>
                    <th scope="col">Artifact</th>
                    <th scope="col">Added by</th>
                    <th scope="col">Outcome</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {data.new_documents.map((row) => (
                    <tr key={row.id} aria-label={`${row.filename || 'Document'}, ${row.artifact_id || 'no artifact ID'}, ${row.status}`}>
                      <td>{formatCell('created_at', row.created_at)}</td>
                      <td>{row.filename}</td>
                      <td>{row.artifact_id || '—'}{row.publication_state ? <small>{row.publication_state}</small> : null}</td>
                      <td>{row.uploader || 'Staff'}</td>
                      <td>{row.status}{row.reason ? <small>{row.reason}</small> : null}</td>
                      <td>
                        {row.artifact_id && row.artifact_id.startsWith('UPL-') && row.status === 'UNIQUE' ? (
                          <div className="staff-inline">
                            {row.publication_state === 'published' && (
                              <Link to={'/artifact/' + encodeURIComponent(row.artifact_id)}>Open</Link>
                            )}
                            <a href={'/api/curator/uploads/' + encodeURIComponent(row.artifact_id) + '/pdf'}>QR PDF</a>
                            {row.publication_state !== 'published' && row.publication_state !== 'deleted' && (
                              <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'approve')}>Approve</button>
                            )}
                            {row.publication_state === 'published' && (
                              <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'unpublish')}>Unpublish</button>
                            )}
                            {row.publication_state === 'deleted' ? (
                              <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'restore')}>Restore</button>
                            ) : (
                              <button disabled={docBusy === row.artifact_id} onClick={() => void updateDocument(row.artifact_id, 'delete')}>Soft delete</button>
                            )}
                          </div>
                        ) : row.artifact_id ? (
                          <Link to={'/artifact/' + encodeURIComponent(row.artifact_id)}>Open</Link>
                        ) : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p>No data yet.</p>
          )}
          <h2>Upload outcomes</h2>
          <DataTable
            caption="Added, duplicate and rejected files"
            items={data.upload_outcomes}
            columns={[['status', 'Outcome'], ['reason', 'Reason'], ['count', 'Files']]}
          />
          <p className="staff-inline">
            <a href={exportUrl('new_documents')}>Export new documents CSV</a> ·{' '}
            <a href={exportUrl('upload_outcomes')}>Export upload outcomes CSV</a>
          </p>
        </>
      )}

      {tab === 'Ask the dashboard' && (
        <>
          <h2>Ask the dashboard</h2>
          <p>
            Ask about scans, exhibits, visitors, questions, answer quality, uploads, or reports. Answers use the museum’s recorded activity.
          </p>
          {askStatus && (
            <p role="status">
              <strong>
                {askStatus.status === 'ready'
                  ? 'Ready'
                  : askStatus.status === 'not_configured'
                    ? 'Not configured'
                    : 'Connection failed'}
                :
              </strong>{' '}
              {askStatus.message}
            </p>
          )}
          <form className="ask-form" onSubmit={(event) => void question(event)} aria-busy={askBusy}>
            <label htmlFor="dashboard-question">Your question</label>
            <input
              id="dashboard-question"
              value={ask}
              onChange={(e) => setAsk(e.target.value)}
              maxLength={500}
              required
              disabled={askBusy}
              placeholder="What is the least visited artifact?"
            />
            <button disabled={askBusy || !ask.trim()}>{askBusy ? 'Asking…' : 'Ask'}</button>
          </form>
          {askBusy && <p role="status" aria-live="polite" className="dashboard-loading">Checking the recorded museum data…</p>}
          {notice && <p role="alert" className="dashboard-ask-error">{notice}</p>}
          <div className="dashboard-example-chips" aria-label="Example questions">
            {[
              'Which artifact has the longest recorded physical dimension?',
              'What is the most common material?',
              'What is the least visited artifact?',
              'How many scans today?',
            ].map((example) => (
              <button key={example} type="button" disabled={askBusy} onClick={() => { setAsk(example); void requestDashboardAnswer(example); }}>
                {example}
              </button>
            ))}
          </div>
          {answer && (
            <section aria-live="polite" aria-busy={askBusy} className={`answer-panel dashboard-answer status-${answer.status || 'answered'}`}>
              {answer.status && <p className="dashboard-answer-status"><strong>{answer.status.replace(/_/g, ' ')}</strong></p>}
              {answer.label && <p><small>{answer.label}</small></p>}
              <h3>{answer.headline || answer.answer}</h3>
              {answer.interpretation?.label && <p className="dashboard-interpretation"><strong>Interpreted as:</strong> {answer.interpretation.label}</p>}
              {answer.coverage?.note && <p className="dashboard-coverage">{answer.coverage.note}</p>}
              {(answer.alternatives?.length ?? 0) > 0 && (
                <div className="dashboard-alternatives" aria-label="Other interpretations">
                  {answer.alternatives!.map((alternative, index) => (
                    <button key={`${alternative.label}-${index}`} type="button" disabled={askBusy || alternative.available === false}
                      title={alternative.available === false ? 'This data is not collected.' : `Ask: ${alternative.question}`}
                      onClick={() => { setAsk(alternative.question); void requestDashboardAnswer(alternative.question); }}>
                      {alternative.label}
                    </button>
                  ))}
                </div>
              )}
              {Array.isArray(answer.suggestions) && answer.suggestions.length > 0 && (
                <div className="dashboard-suggestions" aria-label="Supported questions to try">
                  <p>Try a supported question</p>
                  {answer.suggestions.map((suggestion: string) => (
                    <button key={suggestion} type="button" disabled={askBusy} onClick={() => { setAsk(suggestion); void requestDashboardAnswer(suggestion); }}>
                      {suggestion}
                    </button>
                  ))}
                </div>
              )}
              {Array.isArray(answer.table) && answer.table.length > 0 && (
                <div className="dashboard-ranking">
                  <div className="dashboard-result-actions">
                    <h4>Matching records</h4>
                    <button type="button" onClick={() => exportDashboardCSV(answer.table || [])}>Export CSV</button>
                  </div>
                  <DataTable caption="Artifact evidence and ranking" items={answer.table}
                    columns={Object.keys(answer.table[0]).map((key) => [key, key.replace(/_/g, ' ')]) as [string, string][]} />
                </div>
              )}
              {Array.isArray(answer.artifacts) && answer.artifacts.length > 0 && (
                <div className="dashboard-artifact-cards">
                  {answer.artifacts.slice(0, 10).map((artifact) => (
                    <article key={artifact.artifact_id} className="dashboard-artifact-card">
                      <div className="dashboard-artifact-main">
                        {artifact.image_url && <img src={artifact.image_url} alt={`Collection image for ${artifact.name}`} loading="lazy" />}
                        <div>
                          <p className="dashboard-artifact-number">Artifact {artifact.artifact_no}{artifact.accession_no ? ` · Accession ${artifact.accession_no}` : ''}</p>
                          <h4>{artifact.name}</h4>
                          <p>{artifact.value !== null && artifact.value !== undefined ? `${artifact.value}${artifact.unit ? ` ${artifact.unit}` : ''}` : 'Value not available'}</p>
                          <Link to={`/artifact/${encodeURIComponent(artifact.artifact_id)}`}>Open artifact</Link>
                          {artifact.source_pdf && <p className="dashboard-source">Source: {artifact.source_pdf}{artifact.source_page ? `, page ${artifact.source_page}` : ''}</p>}
                        </div>
                      </div>
                      {artifact.facts && <dl className="dashboard-facts-grid">
                        {([
                          ['Period', artifact.facts.period], ['Origin', artifact.facts.origin],
                          ['Material', artifact.facts.material], ['Dimensions', artifact.facts.dimensions],
                        ] as [string, unknown][]).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ? String(value) : 'Not recorded'}</dd></div>)}
                      </dl>}
                      {artifact.summary && <p className="dashboard-summary">{artifact.summary}</p>}
                      {artifact.usage && <p className="dashboard-usage">
                        Scans: {artifact.usage.scans ?? '—'} · Questions: {artifact.usage.questions ?? '—'} · Average faithfulness: {artifact.usage.avg_faithfulness == null ? '—' : `${artifact.usage.avg_faithfulness}%`}
                      </p>}
                    </article>
                  ))}
                </div>
              )}
              {answer.answer && <button type="button" className="dashboard-copy" onClick={() => {
                void navigator.clipboard?.writeText(String(answer.headline || answer.answer)).then(() => setNotice('Answer copied.'))
                  .catch(() => setNotice('Copy is unavailable in this browser.'));
              }}>Copy answer</button>}
              {answer.date_range && <p>Date range: {answer.date_range.from} to {answer.date_range.to}</p>}
              {(answer.evidence || answer.query || answer.parameters || answer.rows) && (
                <details className="dashboard-query-details">
                  <summary>View query details and source rows</summary>
                  {(answer.evidence?.sql || answer.query) && <><h4>Query</h4><pre><code>{answer.evidence?.sql || answer.query}</code></pre></>}
                  {Array.isArray(answer.evidence?.params || answer.parameters) && (answer.evidence?.params || answer.parameters).length > 0 && <p><strong>Parameters:</strong> {(answer.evidence?.params || answer.parameters).map(String).join(', ')}</p>}
                  {answer.evidence?.row_count !== undefined && <p><strong>Rows:</strong> {answer.evidence.row_count}</p>}
                  {answer.evidence?.data_as_of && <p><strong>Data as of:</strong> {answer.evidence.data_as_of}</p>}
                  {Array.isArray(answer.evidence?.sources) && answer.evidence.sources.length > 0 && <p><strong>Sources:</strong> {answer.evidence.sources.map((source: Item) => source.name).join(', ')}</p>}
                  {Array.isArray(answer.rows) && answer.rows.length > 0 && !answer.table?.length && (
                    <DataTable
                      caption="Exact source rows"
                      items={answer.rows}
                      columns={Object.keys(answer.rows[0]).map((key) => [key, key.replace(/_/g, ' ')]) as [string, string][]}
                    />
                  )}
                  {Array.isArray(answer.rows) && answer.rows.length === 0 && <p>No source rows were returned.</p>}
                </details>
              )}
            </section>
          )}
        </>
      )}

      {tab === 'Reports' && (
        <>
          <h2>Problem reports inbox</h2>
          {reports.length ? reports.map((row) => <ReportCard key={row.id} row={row} onSave={updateReport} />) : <p>No data yet.</p>}
        </>
      )}

      {tab === 'Users' && (
        <>
          <h2>User management</h2>
          <form className="staff-form" onSubmit={(event) => void createUser(event)}>
            <h3>Create account</h3>
            <label htmlFor="new-username">Username</label>
            <input
              id="new-username"
              required
              minLength={3}
              maxLength={80}
              pattern="[A-Za-z][A-Za-z0-9_.-]{2,79}"
              title="Start with a letter; 3-80 letters, numbers, dots, underscores, or hyphens"
              value={newUser.username}
              onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
            />
            <label htmlFor="new-display">Display name</label>
            <input
              id="new-display"
              required
              value={newUser.display_name}
              onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })}
            />
            <label htmlFor="new-email">Email (optional)</label>
            <input
              id="new-email"
              type="email"
              value={newUser.email}
              onChange={(e) => setNewUser({ ...newUser, email: e.target.value })}
            />
            <label htmlFor="new-role">Role</label>
            <select
              id="new-role"
              value={newUser.role}
              onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
            >
              <option>CURATOR</option>
              <option>AUDIENCE</option>
              <option>MANAGER</option>
            </select>
            <label htmlFor="new-user-password">Password</label>
            <input
              id="new-user-password"
              type="password"
              maxLength={1024}
              required
              autoComplete="new-password"
              value={newUser.password}
              onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
            />
            <button>Create account</button>
          </form>
          <div className="table-wrap" tabIndex={0}>
            <table>
              <caption>Accounts and status</caption>
              <thead>
                <tr>
                  <th scope="col">User</th>
                  <th scope="col">Role</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last sign-in</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {users.map((row) => (
                  <tr key={row.id} aria-label={`${row.display_name}, ${row.username}, ${row.role}, ${row.is_active ? 'Active' : 'Disabled'}`}>
                    <td>{row.display_name}<small>{row.username}</small></td>
                    <td>{row.role}</td>
                    <td>{row.is_active ? 'Active' : 'Disabled'}</td>
                    <td>{row.last_login_at ? formatCell('last_login_at', row.last_login_at) : 'Never'}</td>
                    <td>
                      <div className="staff-inline">
                        <select
                          aria-label={'Role for ' + row.username}
                          value={row.role}
                          onChange={(e) => void updateUser(row.id, { role: e.target.value })}
                        >
                          <option>MANAGER</option>
                          <option>CURATOR</option>
                          <option>AUDIENCE</option>
                        </select>
                        <button type="button" onClick={() => void updateUser(row.id, { is_active: !row.is_active })}>
                          {row.is_active ? 'Disable' : 'Enable'}
                        </button>
                        <button type="button" onClick={() => { setResetUserId(row.id); setResetPassword(''); }}>
                          Reset password
                        </button>
                        {(row.role === 'MANAGER' || row.role === 'CURATOR') && row.is_active &&
                          <button type="button" onClick={() => void issueRecoveryCode(row.id, row.username)}>
                            Issue recovery code
                          </button>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {resetUserId !== null && (
            <form className="staff-form" onSubmit={(event) => void submitResetPassword(event)}>
              <h3>Reset password for {users.find(row => row.id === resetUserId)?.username}</h3>
              <label htmlFor="reset-user-password">New password</label>
              <input
                id="reset-user-password"
                type="password"
                maxLength={1024}
                required
                autoComplete="new-password"
                value={resetPassword}
                onChange={(e) => setResetPassword(e.target.value)}
              />
              <div className="staff-inline">
                <button type="submit">Save new password</button>
                <button type="button" onClick={() => { setResetUserId(null); setResetPassword(''); }}>Cancel</button>
              </div>
            </form>
          )}
          {issuedRecovery && <div className="staff-form" role="status">
            <h3>Recovery code for {issuedRecovery.username}</h3>
            <p>Valid for 15 minutes and usable once. Share it privately; it will not be shown again.</p>
            <code>{issuedRecovery.code}</code>
            <button type="button" onClick={() => setIssuedRecovery(null)}>Dismiss code</button>
          </div>}
          <h2>Recent sign-ins (audit log)</h2>
          <DataTable
            caption="Recent login attempts and outcomes"
            items={recentLogins}
            columns={[['created_at', 'Time'], ['target', 'Username'], ['role', 'Role'], ['result', 'Outcome']]}
          />
        </>
      )}
        </div>
      </div>
    </section>
  );
}

function ReportCard({ row, onSave }: { row: Item; onSave: (id: string, status: string, note: string, reply?: boolean) => Promise<void> }) {
  const [status, setStatus] = useState(row.status);
  const [note, setNote] = useState(row.resolution_note || '');
  return (
    <article className="report-card">
      <h3>{row.category.replace(/_/g, ' ')}</h3>
      <p>{row.message}</p>
      <p>
        <small>
          {formatCell('created_at', row.created_at)} · {row.name || 'Anonymous'} {row.email ? '· ' + row.email : ''}
          {row.page_url ? ' · Page: ' + row.page_url : ''}
        </small>
      </p>
      {row.screenshot_path && <a href={'/api/manager/reports/' + row.id + '/screenshot'}>View screenshot</a>}
      <div className="staff-inline">
        <label htmlFor={'report-status-' + row.id}>Status</label>
        <select id={'report-status-' + row.id} value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="new">New</option>
          <option value="in_progress">In progress</option>
          <option value="resolved">Resolved</option>
        </select>
        <label htmlFor={'report-note-' + row.id}>Resolution note</label>
        <textarea id={'report-note-' + row.id} value={note} onChange={(e) => setNote(e.target.value)} maxLength={4000} />
        <button onClick={() => void onSave(row.id, status, note)}>Save</button>
        {row.email && <button onClick={() => void onSave(row.id, status, note, true)}>Save and reply by email</button>}
      </div>
    </article>
  );
}
