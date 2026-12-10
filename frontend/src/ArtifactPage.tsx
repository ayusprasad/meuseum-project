import React, { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import { SupportedText } from './safeText';
import { EvaluationLine } from './EvaluationLine';
import { useSpeaker, useVoiceCapture } from './voice';
import { apiFetch } from './auth';

export type Artifact = {
  id: string;
  name: string;
  details: Record<string, string>;
  summary: string;
  suggested_questions: string[];
  image_url: string;
  qr_url: string;
  source?: 'original' | 'uploaded';
  uploaded_at?: number;
  pdf_url?: string;
};

export type Pipeline = {
  path:
    | 'structured_fast_path'
    | 'corrective_rag_local'
    | 'corrective_rag_web'
    | 'refusal_no_llm'
    | 'refusal_with_llm'
    | 'cache_hit';
  source?: string | null;
  vector_db: { queried: boolean; chunk_ids: string[]; pages: number[] };
  llm: { used: boolean; model: string | null; prompt_tokens: number | null; output_tokens: number | null };
  web: {
    used: boolean;
    urls: string[];
    provider?: string | null;
    provider_message?: string | null;
    provider_attempts?: { provider: string; result: string }[];
    provider_calls?: number;
    attempted?: boolean;
  };
  integrity: { passed: boolean | null; checks: { name: string; ok: boolean }[] };
  roamed?: { used: boolean; sources: { artifact_id: string; title: string; page: number }[] };
};

export type SentenceSupport = {
  sentence: string;
  supported: boolean;
  lexical_overlap: number;
  missing_entities: string[];
  best_span_overlap?: number;
  number_mismatch?: boolean;
  relation_mismatch?: boolean;
  embedding_similarity?: number | null;
  cross_encoder_score?: number | null;
  support_method?: string;
};

export type Scores = {
  status: 'ready' | 'unavailable';
  reason?: string;
  qa_id?: string;
  method?: string;
  calibrated?: boolean;
  faithfulness?: number | null;
  estimated_accuracy?: number | null;
  hallucination_check?: 'Passed' | 'Review needed' | 'Likely unsupported' | 'N/A';
  supported_count?: number;
  unsupported_count?: number;
  scored_sentence_count?: number;
  filtered_unsupported_count?: number;
  scoring_ms?: number;
  accuracy_features?: {
    calibration_path?: string | null;
    calibration_n?: number | null;
  };
  refusal?: { refused: boolean; reason_code: string | null };
  unsupported_claims?: string[];
  sentence_support?: SentenceSupport[];
  sources?: { museum: number[]; roamed?: { artifact_id: string; title: string; page: number }[]; web: string[]; structured: boolean };
};

export type Message = {
  id?: string;
  role: 'user' | 'assistant';
  text: string;
  pages?: number[];
  error?: boolean;
  verify?: boolean;
  pipeline?: Pipeline;
  scores?: Scores;
  checking?: boolean;
  statusText?: string;
  voice?: boolean;
  complete?: boolean;
  stopped?: boolean;
  questionText?: string;
};

function FeedbackButtons({ qaId }: { qaId: string }) {
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(rating: -1 | 1) {
    if (busy || sent) return;
    setBusy(true);
    setError('');
    try {
      const response = await apiFetch('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ qa_id: qaId, rating }),
      });
      if (!response.ok) throw new Error('Feedback was not saved');
      setSent(true);
    } catch {
      setError('Could not save your rating. Please try again.');
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="answer-feedback" role="group" aria-label="Rate this answer">
      {sent ? <span>Thanks for your feedback.</span> : <>
        <button type="button" aria-label="Mark answer helpful" disabled={busy} onClick={() => void submit(1)}>👍</button>
        <button type="button" aria-label="Mark answer not helpful" disabled={busy} onClick={() => void submit(-1)}>👎</button>
      </>}
      {error && <span role="alert">{error}</span>}
    </div>
  );
}

function MicIcon() {
  return (
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
      <rect x="9" y="3" width="6" height="12" rx="3" />
      <path d="M5 11a7 7 0 0 0 14 0M12 18v3m-4 0h8" />
    </svg>
  );
}

function SpeakerIcon() {
  return (
    <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4 9v6h4l5 4V5L8 9H4z" />
      <path d="M16 9a5 5 0 0 1 0 6m2-9a9 9 0 0 1 0 12" />
    </svg>
  );
}

function sourceDomain(raw: string) {
  try {
    const u = new URL(raw);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.hostname : '';
  } catch {
    return '';
  }
}

function providerLabel(provider: string) {
  const labels: Record<string, string> = {
    openai: 'OpenAI web search',
    tavily: 'Tavily Search',
    tavily_keyless: 'Tavily keyless search',
    wikipedia: 'Wikipedia (keyless)',
    ddgs: 'DuckDuckGo search',
    brave: 'Brave Search',
    cache: 'cached web source',
    disabled: 'disabled',
  };
  return labels[provider] || provider;
}

function WebSourceLinks({ urls }: { urls: string[] }) {
  const unique = [...new Set(urls)];
  if (!unique.length) return null;
  return (
    <div className="web-source-list" aria-label="Websites used for this answer">
      <span>Websites used:</span>
      {unique.map((url) =>
        sourceDomain(url) ? (
          <a key={url} className="web-source-link" href={url} target="_blank" rel="noopener noreferrer" aria-label={`${sourceDomain(url)} ↗`}>
            {url} ↗
          </a>
        ) : null
      )}
    </div>
  );
}

function ScorePanel({ message }: { message: Message }) {
  const scores = message.scores;
  const webAnswer = message.pipeline?.path === 'corrective_rag_web';
  const webUrls = webAnswer ? (message.pipeline?.web.urls || scores?.sources?.web || []) : [];
  if (message.error || message.stopped || !scores || scores.status === 'unavailable')
    return <><EvaluationLine message={message} />{!message.error && !message.stopped && <WebSourceLinks urls={webUrls} />}</>;
  const declined = scores.refusal?.refused;
  const reason: Record<string, string> = {
    not_in_records: 'not found in museum records',
    off_topic: 'outside the scope of this guide',
    no_web_results: 'no web results found',
    web_unreachable: 'web search unavailable',
    low_confidence: 'evidence could not be verified',
  };
  return (
    <div className="answer-check">
      <EvaluationLine message={message} />
      {declined && <div className="declined">Declined: {reason[scores.refusal?.reason_code || ''] || 'not found in museum records'}</div>}
      <div className="score-sources" aria-label="Answer sources">
        {Boolean(webUrls.length) && (
          <span className="source-badge internet-badge">
            Internet · {webUrls.length} {webUrls.length === 1 ? 'source' : 'sources'}
          </span>
        )}
        {scores.sources?.structured && <span className="source-badge">Structured record</span>}
        {!webAnswer && scores.sources?.museum.map((p) => (
          <span className="source-badge" key={p}>
            Museum records p.{p}
          </span>
        ))}
        {scores.sources?.roamed?.map((source) => (
          <span className="source-badge" key={`${source.artifact_id}:${source.page}`}>
            {source.title} ({source.artifact_id}) p.{source.page}
          </span>
        ))}
      </div>
      <WebSourceLinks urls={webUrls} />
      {!declined && (scores.hallucination_check === 'Review needed' || scores.hallucination_check === 'Likely unsupported') && (
        <div className="verify-note">Verify with museum staff</div>
      )}
      <details className="check-details">
        <summary>How was this checked?</summary>
        <div className="check-body">
          <p>
            Method:{' '}
            {scores.method === 'evidence_support_v2' ? 'normalized evidence, entity, number, date, and relation checks; semantic models are tie-breakers only' : scores.method}.{' '}
            {scores.calibrated ? 'Estimated accuracy is monotonic-calibrated on the stored evaluation labels, not human verified.' : 'Estimated accuracy is N/A because required inputs are unavailable.'}
          </p>
          {message.pipeline && <p>Path: {message.pipeline.path.replace(/_/g, ' ')}</p>}
          {message.pipeline?.web.provider && (
            <p>
              {message.pipeline.web.provider_message || `Internet provider: ${providerLabel(message.pipeline.web.provider)}`}
            </p>
          )}
          {(scores.sentence_support || []).map((s, i) => (
            <div className="sentence-check" key={i}>
              <b>{s.supported ? '✓ Supported' : '✕ Not supported'}</b>
              <span>{s.sentence}</span>
            </div>
          ))}
          {(message.pipeline?.integrity.checks || []).map((c, i) => (
            <div className="pipeline-check" key={i}>
              {c.ok ? '✓ Passed' : '✕ Failed'}: {c.name.replace(/_/g, ' ')}
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}

export default function ArtifactPage({ onBackendState }: { onBackendState?: (ok: boolean) => void }) {
  const location = useLocation();
  const { id } = useParams();
  const [item, setItem] = useState<Artifact | null>(null);
  const [error, setError] = useState('');
  const [imgBroken, setImgBroken] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState('');
  const [loading, setLoading] = useState(false);
  const [last, setLast] = useState('');
  const [autoVoice, setAutoVoice] = useState(localStorage.getItem('museum-auto-voice') !== 'false');
  const [readVoice, setReadVoice] = useState(localStorage.getItem('museum-read-voice') !== 'false');
  const [voiceDraft, setVoiceDraft] = useState(false);
  const [language, setLanguage] = useState(() => (navigator.language.toLowerCase() === 'en-us' ? 'en-US' : 'en-IN'));
  const [qaLoggingEnabled, setQaLoggingEnabled] = useState(false);
  const [roamingRag, setRoamingRag] = useState(true);
  const [allowWeb, setAllowWeb] = useState(localStorage.getItem('museum-allow-web') !== 'false');

  const end = useRef<HTMLDivElement>(null);
  const activeAnswer = useRef<string | null>(null);
  const chatAbort = useRef<AbortController | null>(null);
  const userStopped = useRef(false);
  const artifactSeq = useRef(0);
  const askingLock = useRef(false);
  const session = useRef(
    sessionStorage.getItem('museum-session') || `visitor-${Date.now()}-${Math.random().toString(36).slice(2)}`
  );
  sessionStorage.setItem('museum-session', session.current);

  const voiceSettings = useRef({ autoVoice, readVoice });
  voiceSettings.current = { autoVoice, readVoice };
  const latestAnswer = useRef<string | null>(null);

  const speaker = useSpeaker(language);

  useEffect(() => {
    let active = true;
    fetch('/api/health').then((response) => response.json()).then((health) => {
      if (active) { setQaLoggingEnabled(Boolean(health.qa_logging_enabled)); setRoamingRag(Boolean(health.roaming_rag)); }
    }).catch(() => {});
    return () => { active = false; };
  }, []);
  const voice = useVoiceCapture({
    language,
    stopSpeech: speaker.stop,
    onText: (text) => {
      setQuestion(text);
      setVoiceDraft(true);
    },
    onFinal: (text, confident) => {
      if (confident && voiceSettings.current.autoVoice) void ask(text, true);
    },
  });

  useEffect(() => {
    return () => {
      chatAbort.current?.abort();
      chatAbort.current = null;
      askingLock.current = false;
      activeAnswer.current = null;
      voice.cleanup();
      speaker.stop();
    };
  }, [id]);

  useEffect(() => {
    const seq = ++artifactSeq.current;
    chatAbort.current?.abort();
    chatAbort.current = null;
    askingLock.current = false;
    activeAnswer.current = null;
    setLoading(false);
    setItem(null);
    setError('');
    setImgBroken(false);
    setMessages((location.state?.uploadConversation as Message[] | undefined) || []);

    let active = true;
    let pollTimer: number | null = null;
    let activeController: AbortController | null = null;
    let attempt = 0;

    const loadArtifact = () => {
      if (!active || seq !== artifactSeq.current) return;
      const ctrl = new AbortController();
      activeController = ctrl;
      const tid = window.setTimeout(() => ctrl.abort(), 10000);
      const fromScan = Boolean((location.state as { fromScan?: boolean } | null)?.fromScan);
      fetch('/api/artifacts/' + encodeURIComponent(id || '') + (fromScan && attempt === 0 ? '?via=scan' : ''), { signal: ctrl.signal })
        .then(async (r) => {
          // Any HTTP response proves that the API process answered; classify endpoint errors locally.
          onBackendState?.(true);
          let payload: { message?: string } = {};
          if (!r.ok) {
            try { payload = await r.json(); } catch {}
          }
          if (r.status === 409 && String(payload.message || '').toLowerCase().includes('still being prepared') && attempt < 20) {
            attempt += 1;
            if (active && seq === artifactSeq.current) {
              setError('');
              pollTimer = window.setTimeout(loadArtifact, 1000);
            }
            return null;
          }
          if (r.status === 404) {
            throw new Error(payload.message || 'This artifact could not be found.');
          }
          if (!r.ok) {
            throw new Error(payload.message || 'Could not load this artifact right now.');
          }
          return r.json();
        })
        .then((data) => {
          if (data && active && seq === artifactSeq.current) {
            setError('');
            setItem(data);
          }
        })
        .catch((e) => {
          if (!active || seq !== artifactSeq.current) return;
          if (e instanceof Error && e.name === 'AbortError') {
            onBackendState?.(false);
            setError('Artifact loading timed out. Please try again.');
          } else if (e instanceof TypeError) {
            onBackendState?.(false);
            setError('Could not load this artifact. Check the connection and try again.');
          } else {
            const msg = e instanceof Error ? e.message : 'This artifact could not be found.';
            setError(msg === 'Failed to fetch' ? 'Could not load this artifact. Check the connection and try again.' : msg);
          }
        })
        .finally(() => window.clearTimeout(tid));
    };

    loadArtifact();

    return () => {
      active = false;
      activeController?.abort();
      if (pollTimer !== null) window.clearTimeout(pollTimer);
    };
  }, [id]);

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [messages]);

  useEffect(() => {
    if (!item) return;
    const ctrl = new AbortController();
    const tid = window.setTimeout(() => ctrl.abort(), 5000);
    void apiFetch('/api/artifacts/' + encodeURIComponent(item.id) + '/warm', {
      method: 'POST',
      signal: ctrl.signal,
    })
      .catch(() => {})
      .finally(() => window.clearTimeout(tid));
    return () => {
      ctrl.abort();
      window.clearTimeout(tid);
    };
  }, [item?.id]);

  function speakerControls(key: string, text: string, ready: boolean) {
    const active = speaker.active === key;
    return (
      <div className="speaker-controls">
        <button
          type="button"
          className="speaker-button"
          aria-label="Read answer aloud"
          disabled={!ready}
          onClick={() => speaker.speak(key, text)}
        >
          <SpeakerIcon />
        </button>
        {active && (
          <>
            <button
              type="button"
              className="speaker-button"
              aria-label={speaker.state === 'paused' ? 'Resume reading' : 'Pause reading'}
              onClick={speaker.pause}
            >
              {speaker.state === 'paused' ? '▶' : 'Ⅱ'}
            </button>
            <button type="button" className="speaker-button" aria-label="Stop reading" onClick={speaker.stop}>
              ■
            </button>
          </>
        )}
      </div>
    );
  }

  function stopGeneration() {
    userStopped.current = true;
    chatAbort.current?.abort();
  }

  async function ask(q: string, fromVoice = false, replaceAnswerId?: string) {
    q = q.trim();
    if (!q || askingLock.current || loading || !item) return;
    askingLock.current = true;
    userStopped.current = false;
    voice.cancel();
    speaker.stop();
    setLast(q);
    if (!replaceAnswerId) {
      setQuestion('');
      setVoiceDraft(false);
    }

    const history = messages
      .filter((m) => m.id !== replaceAnswerId && !m.error && m.text.trim())
      .slice(-8)
      .map(({ role, text }) => ({ role, text }));

    const answerId = replaceAnswerId || `answer-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    activeAnswer.current = answerId;
    latestAnswer.current = answerId;
    let answerText = '';
    let answerDone = false;
    let scoresReceived = false;

    if (replaceAnswerId) {
      setMessages((m) =>
        m.map((v) =>
          v.id === replaceAnswerId
            ? { id: replaceAnswerId, role: 'assistant', text: '', checking: true, error: false, stopped: false, questionText: q }
            : v
        )
      );
    } else {
      setMessages((m) => [
        ...m,
        { role: 'user', text: q, voice: fromVoice },
        { id: answerId, role: 'assistant', text: '', checking: true, questionText: q },
      ]);
    }
    setLoading(true);

    const ctrl = new AbortController();
    chatAbort.current = ctrl;
    let streamTimer = window.setTimeout(() => ctrl.abort(), 45000);
    const resetStreamTimer = () => {
      window.clearTimeout(streamTimer);
      streamTimer = window.setTimeout(() => ctrl.abort(), 45000);
    };

    try {
      const res = await apiFetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          artifact_id: item.id,
          question: q,
          history,
          session_id: session.current,
          allow_web: roamingRag ? false : allowWeb,
          language,
          input_mode: fromVoice ? 'voice' : 'text',
        }),
        signal: ctrl.signal,
      });
      if (!res.ok || !res.body) {
        if (res.status >= 500 || res.status === 503 || res.status === 504) onBackendState?.(false);
        let msg = 'Could not start an answer.';
        try {
          const payload = await res.json();
          if (payload?.message) msg = payload.message;
        } catch {}
        throw new Error(msg);
      }
      onBackendState?.(true);

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let done = false;

      while (!done) {
        const part = await reader.read();
        resetStreamTimer();
        done = part.done;
        buffer += decoder.decode(part.value || new Uint8Array(), { stream: !done });
        let ix;
        while ((ix = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, ix);
          buffer = buffer.slice(ix + 2);
          const kind = block.match(/^event: (.+)$/m)?.[1];
          const raw = block.match(/^data: (.+)$/m)?.[1];
          if (!raw) continue;
          const value = JSON.parse(raw);

          if (kind === 'token') {
            answerText += value;
            setMessages((m) =>
              m.map((v) => (v.id === answerId ? { ...v, text: v.text + value, statusText: undefined } : v))
            );
          } else if (kind === 'sources' || kind === 'status') {
            setMessages((m) =>
              m.map((v) =>
                v.id === answerId
                  ? {
                      ...v,
                      pages: kind === 'status' ? value.pages : value,
                      statusText:
                        kind === 'status' && value.branch === 'searching_web'
                          ? 'Searching the web...'
                          : kind === 'status' && value.branch === 'queued'
                            ? value.position
                              ? `Waiting in queue (#${value.position})...`
                              : 'Waiting in queue...'
                            : v.statusText,
                    }
                  : v
              )
            );
          } else if (kind === 'done') {
            answerDone = true;
            setMessages((m) =>
              m.map((v) =>
                v.id === answerId
                  ? { ...v, pipeline: value.pipeline, verify: value.groundedness?.ok === false, complete: true }
                  : v
              )
            );
            if (activeAnswer.current === answerId) {
              activeAnswer.current = null;
              askingLock.current = false;
              setLoading(false);
            }
          } else if (kind === 'scores') {
            scoresReceived = true;
            setMessages((m) => m.map((v) => (v.id === answerId ? { ...v, scores: value, checking: false } : v)));
            if (
              fromVoice &&
              voiceSettings.current.readVoice &&
              latestAnswer.current === answerId &&
              answerDone &&
              value.status === 'ready' &&
              typeof value.faithfulness === 'number' &&
              value.faithfulness >= 72
            ) {
              speaker.speak(answerId, answerText);
            }
          } else if (kind === 'error') {
            throw new Error(typeof value === 'string' ? value : value?.message || 'Could not complete the answer.');
          }
        }
      }

      if (!answerDone) {
        throw new Error('The answer stream was interrupted before completion.');
      }
      if (!scoresReceived) {
        setMessages((m) => m.map((v) => v.id === answerId
          ? { ...v, checking: false, scores: { status: 'unavailable', reason: 'missing_scores_event' } }
          : v));
      }
    } catch (e) {
      if (userStopped.current) {
        setMessages((m) =>
          m.map((v) =>
            v.id === answerId
              ? {
                  ...v,
                  text: v.text.trim() ? v.text + ' (stopped)' : 'Stopped.',
                  checking: false,
                  stopped: true,
                  complete: false,
                }
              : v
          )
        );
      } else {
        if (e instanceof TypeError) onBackendState?.(false);
        const errText =
          e instanceof Error && e.name === 'AbortError'
            ? 'The answer timed out. Please try again.'
            : e instanceof Error
              ? e.message
              : 'Something went wrong.';
        setMessages((m) =>
          m.map((v) => (v.id === answerId ? { ...v, text: errText, error: true, checking: false } : v))
        );
      }
    } finally {
      window.clearTimeout(streamTimer);
      if (chatAbort.current === ctrl) chatAbort.current = null;
      if (activeAnswer.current === answerId) {
        activeAnswer.current = null;
        askingLock.current = false;
        setLoading(false);
      }
    }
  }

  if (error) {
    return (
      <div className="empty" role="alert">
        <p>{error}</p>
        <Link to="/">← Scan another artifact</Link>
      </div>
    );
  }

  if (!item) return <div className="skeleton" aria-label="Loading artifact" role="status" />;

  return (
    <div className="artifact-page">
      <Link
        className="back"
        to="/"
        onClick={() => {
          voice.cleanup();
          speaker.stop();
        }}
      >
        ← &nbsp; SCAN ANOTHER ARTIFACT
      </Link>
      <div className="artifact-header">
        <div>
          <div className="eyebrow">
            <span /> FROM THE COLLECTION
          </div>
          <h1>{item.name}</h1>
          <p className="record-id">OBJECT RECORD &nbsp; / &nbsp; {item.id}</p>
        </div>
        <div className="header-mark" aria-hidden="true">
          ✳
        </div>
      </div>

      <section className="object-card">
        <div className="art-image">
          {imgBroken ? (
            <div className="img-fallback" role="img" aria-label={item.name}>
              Image temporarily unavailable
            </div>
          ) : (
            <img
              src={item.image_url}
              alt={item.name}
              width={460}
              height={460}
              decoding="async"
              onError={() => setImgBroken(true)}
            />
          )}
          <span>THE COLLECTION &nbsp; / &nbsp; {item.id}</span>
        </div>
        <div className="object-info">
          <div className="eyebrow small">THE DETAILS</div>
          <h2>A closer look.</h2>
          <dl>
            {Object.entries(item.details)
              .slice(0, 8)
              .map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
          </dl>
          <div className="qr-meta">
            <img src={item.qr_url} alt="Artifact QR code" width={68} height={68} loading="lazy" decoding="async" />
            <div>
              <b>Keep exploring</b>
              <p>Scan this code to return to the object.</p>
            </div>
          </div>
        </div>
      </section>

      <section className="story">
        {item.source === 'uploaded' && <p className="community-badge">Community-added{item.uploaded_at ? ' · ' + new Date(item.uploaded_at * 1000).toLocaleDateString(undefined, { dateStyle: 'medium' }) : ''}</p>}
        {item.pdf_url && <a className="document-download" href={item.pdf_url} download>Download source PDF</a>}
        <div className="eyebrow small">THE STORY IN BRIEF</div>
        <p>{item.summary}</p>
      </section>

      <section className="chat" id="chat">
        <div className="chat-intro">
          <div className="eyebrow small">CURIOUS ABOUT THIS OBJECT?</div>
          <h2>
            Let’s talk <em>about it.</em>
          </h2>
          <p>Ask a question and explore the museum’s record together.</p>
          <Link className="document-download" to="/add-document">Upload a PDF and ask</Link>
          <span className="asterisk" aria-hidden="true">
            ✳
          </span>
        </div>
        <div className="conversation">
          <div className="chat-heading">
            <div>
              <span className="avatar" aria-hidden="true">
                ✳
              </span>
              <span>
                <b>Museum guide</b>
                <small>Here to help you explore</small>
              </span>
            </div>
            <span className="online">● ONLINE</span>
          </div>

          <div className="messages" aria-live="polite">
            <div className="bubble assistant">
              Hello! What would you like to know about {item.name}?
              {speakerControls('greeting', `Hello! What would you like to know about ${item.name}?`, true)}
            </div>
            {messages.map((m, i) => (
              <div
                className={'bubble ' + m.role + (m.pipeline?.path === 'corrective_rag_web' ? ' internet-answer' : '')}
                key={m.id || i}
              >
                {m.voice && (
                  <span className="voice-mark" aria-label="Voice question">
                    🎙{' '}
                  </span>
                )}
                {m.text ? (
                  <span className="bubble-text">
                    <SupportedText text={m.text} sentences={m.scores?.sentence_support} />
                  </span>
                ) : (
                  <span className="typing">{m.statusText || <>Thinking<span>...</span></>}</span>
                )}
                {m.pages?.length && !m.scores && m.pipeline?.path !== 'corrective_rag_web' && m.statusText !== 'Searching the web...' ? (
                  <div className="sources">
                    {m.pages.map((p) => (
                      <span key={p}>Found it on p.{p}</span>
                    ))}
                  </div>
                ) : null}
                {m.role === 'assistant' && <ScorePanel message={m} />}
                {m.role === 'assistant' && m.scores?.qa_id && <FeedbackButtons qaId={m.scores.qa_id} />}
                {m.role === 'assistant' &&
                  !m.error &&
                  !m.stopped &&
                  speakerControls(m.id || String(i), m.text, Boolean(m.complete && m.scores))}
                {m.verify && !m.scores && <div className="verify-note">Please verify with museum staff.</div>}
                {m.error && (
                  <button
                    type="button"
                    className="retry"
                    onClick={() => void ask(m.questionText || last, false, m.id)}
                  >
                    Retry
                  </button>
                )}
              </div>
            ))}
            <div ref={end} />
          </div>

          {messages.length === 0 && (
            <div className="suggestions">
              {item.suggested_questions.map((q) => (
                <button type="button" key={q} onClick={() => void ask(q)}>
                  {q} ↗
                </button>
              ))}
            </div>
          )}

          {speaker.hint && (
            <p className="voice-hint" role="status">
              {speaker.hint}
            </p>
          )}

          <details className="voice-settings">
            <summary>Voice settings</summary>
            <label>
              <input
                type="checkbox"
                checked={autoVoice}
                onChange={(e) => {
                  setAutoVoice(e.target.checked);
                  localStorage.setItem('museum-auto-voice', String(e.target.checked));
                }}
              />{' '}
              Auto-send voice questions
            </label>
            <label>
              <input
                type="checkbox"
                checked={readVoice}
                onChange={(e) => {
                  setReadVoice(e.target.checked);
                  localStorage.setItem('museum-read-voice', String(e.target.checked));
                }}
              />{' '}
              Read answers aloud
            </label>
            <label>
              Speech language{' '}
              <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                <option value="en-IN">English (India)</option>
                <option value="en-US">English (United States)</option>
                <option value="hi-IN" disabled>
                  Hindi — not verified
                </option>
                <option value="bn-IN" disabled>
                  Bengali — not verified
                </option>
              </select>
            </label>
            <p className="voice-privacy">
              {voice.usingBrowser
                ? 'Browser speech recognition may send audio to its provider.'
                : 'Server speech recognition stays on this computer.'}
            </p>
          </details>

          {!roamingRag && <label className="web-consent">
            <input
              type="checkbox"
              checked={allowWeb}
              onChange={(e) => {
                setAllowWeb(e.target.checked);
                localStorage.setItem('museum-allow-web', String(e.target.checked));
              }}
            />{' '}
            Allow internet search
          </label>}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void ask(question, voiceDraft);
            }}
            className="chat-form"
          >
            <label className="sr-only" htmlFor="question">
              Your question
            </label>
            <input
              id="question"
              maxLength={2000}
              placeholder="Ask anything about this object…"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
            />
            <button
              type="button"
              className={'mic-button ' + (voice.listening ? 'listening' : '')}
              aria-label="Speak your question"
              aria-pressed={voice.listening}
              title={voice.reason || (voice.listening ? 'Stop recording and transcribe' : 'Speak your question')}
              disabled={!voice.canListen || voice.starting || loading}
              onClick={() => (voice.listening ? voice.stop() : void voice.start(question))}
            >
              {voice.listening ? '■' : <MicIcon />}
            </button>
            {loading ? (
              <button
                type="button"
                className="stop-button"
                aria-label="Stop generating"
                title="Stop generating"
                onClick={stopGeneration}
              >
                ■
              </button>
            ) : (
              <button type="submit" className="send-button" disabled={!question.trim()} aria-label="Send question">
                ↑
              </button>
            )}
          </form>

          <div className="voice-status" role="status" aria-live="polite">
            {voice.status}
          </div>
          <p className="chat-foot">Answers are based on the museum’s available records.</p>
          {qaLoggingEnabled && <p className="privacy-note">Questions are stored anonymously to improve the guide.</p>}
        </div>
      </section>
    </div>
  );
}
