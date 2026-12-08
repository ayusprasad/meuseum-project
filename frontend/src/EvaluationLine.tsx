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
  const unsupported = scores.unsupported_count ?? (sentences?.length ? sentences.filter(s => !s.supported).length : scores.unsupported_claims?.length);
  const integrity = message.pipeline?.integrity.passed;
  const assessed = evaluated && typeof scores.faithfulness === 'number' && Boolean(scores.scored_sentence_count ?? sentences?.length);
  const verdict = !ready ? 'Unavailable' : refused ? 'N/A' : scores.hallucination_check || (assessed ? ((unsupported ?? 0) ? 'Review needed' : 'Passed') : 'N/A');
  const flagged = evaluated && (integrity === false || verdict === 'Review needed' || verdict === 'Likely unsupported' || (unsupported ?? 0) > 0);
  const sourceNames = [
    ...(scores.sources?.structured ? ['structured record'] : []),
    ...((scores.sources?.museum || []).map((p) => `museum records p.${p}`)),
    ...((scores.sources?.web || []).map((url) => { try { return new URL(url).hostname; } catch { return 'web source'; } })),
  ];
  const sourceLabel = sourceNames.length ? [...new Set(sourceNames)].join(', ') : 'available evidence';
  const calibrationPath = scores.accuracy_features?.calibration_path?.replace(/_/g, ' ');
  const accuracyTitle = scores.calibrated && scores.accuracy_features?.calibration_n
    ? `Isotonic estimate from ${scores.accuracy_features.calibration_n} ${calibrationPath || 'pipeline'} evaluation answers; labels are automatic and this is not a guarantee.`
    : 'N/A when the selected path does not have all calibration inputs; this estimate is not a guarantee.';
  return (
    <div className={`score-row${flagged ? ' score-review' : ''}`} role="region" aria-label="Answer evaluation" tabIndex={0}
      title="Automatic evidence support checks are not a guarantee of factual accuracy. Scroll sideways to see all metrics on a small screen.">
      <span>Faithfulness <strong>{evaluated ? percent(scores.faithfulness) : 'N/A'}</strong></span>
      <span title={accuracyTitle}>Est. accuracy <strong>{evaluated ? percent(scores.estimated_accuracy) : 'N/A'}</strong></span>
      <span title={`${supported ?? 0} of ${scores.scored_sentence_count ?? sentences?.length ?? 0} sentences are supported by ${sourceLabel}.`}>Supported sentences <strong>{evaluated && (scores.scored_sentence_count ?? sentences?.length) ? `${scores.supported_count ?? supported}/${scores.scored_sentence_count ?? sentences?.length}` : 'N/A'}</strong></span>
      <span>Unsupported <strong>{evaluated && (scores.scored_sentence_count ?? sentences?.length) ? unsupported : 'N/A'}</strong></span>
      <span>Integrity <strong>{integrity === true ? 'Passed' : integrity === false ? 'Failed' : 'Unknown'}</strong></span>
      <span>Hallucination check <strong>{verdict}</strong></span>
      {evaluated && (scores.filtered_unsupported_count ?? 0) > 0 && <span title="Unsupported claims were removed before the answer was shown.">Unsupported removed <strong>{scores.filtered_unsupported_count}</strong></span>}
      {!ready && <span>Score unavailable</span>}
    </div>
  );
}
