import type { Message } from './ArtifactPage';

const percent = (value: number | null | undefined) =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
    ? `${Math.round(value)}%`
    : 'N/A';

/** Display observations from the scores event; never invent successful checks. */
export function EvaluationLine({ message }: { message: Message }) {
  if (!message.text) return null;
  if (message.error || message.stopped) {
    return <div className="score-unavailable" role="status">Evaluation unavailable: answer incomplete</div>;
  }
  const scores = message.scores;
  if (!scores) return message.checking ? <div className="score-pending" role="status">Checking answer…</div> : null;
  const ready = scores.status === 'ready';
  const refused = ready && scores.refusal?.refused;
  const evaluated = ready && !refused;
  const sentences = scores.sentence_support;
  const supported = sentences?.filter(s => s.supported).length;
  const unsupported = sentences?.length ? sentences.filter(s => !s.supported).length : scores.unsupported_claims?.length;
  const integrity = message.pipeline?.integrity.passed;
  const flagged = evaluated && (integrity === false || (typeof scores.faithfulness === 'number' && scores.faithfulness < 72) || (unsupported ?? 0) > 0);
  const assessed = evaluated && typeof scores.faithfulness === 'number' && !!sentences?.length;
  const verdict = !ready ? 'Unavailable' : refused ? 'N/A (refused)' : flagged ? 'Review needed' : assessed ? 'Not flagged' : 'Not assessed';
  return (
    <div className={`score-row${flagged ? ' score-review' : ''}`} role="region" aria-label="Answer evaluation" tabIndex={0}
      title="Automatic lexical/entity checks can miss hallucinations. Accuracy is an estimate, not verified factual accuracy. Supported counts refer to answer sentences. Scroll sideways to see all metrics on a small screen.">
      <span>Faithfulness <strong>{evaluated ? percent(scores.faithfulness) : 'N/A'}</strong></span>
      <span title={scores.calibrated ? 'Calibrated estimate; not a guarantee' : 'Uncalibrated estimate; not a guarantee'}>Est. accuracy <strong>{evaluated ? percent(scores.estimated_accuracy) : 'N/A'}</strong></span>
      <span>Supported sentences <strong>{evaluated && sentences?.length ? `${supported}/${sentences.length}` : 'N/A'}</strong></span>
      <span>Unsupported <strong>{evaluated && unsupported !== undefined ? unsupported : 'N/A'}</strong></span>
      <span>Integrity <strong>{integrity === true ? 'Passed' : integrity === false ? 'Failed' : 'Unknown'}</strong></span>
      <span>Hallucination check <strong>{verdict}</strong></span>
      {!ready && <span>Score unavailable</span>}
    </div>
  );
}
