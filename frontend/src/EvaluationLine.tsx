import type { Message } from './ArtifactPage';

const percent = (value: number | null | undefined) =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
    ? `${Math.round(value)}%`
    : 'N/A';

function trustLabel(message: Message) {
  const scores = message.scores;
  if (message.error || message.stopped) return 'Answer incomplete';
  if (!scores && message.checking) return 'Checking the answer';
  if (!scores || scores.status === 'unavailable') return 'Source check unavailable';
  if (scores.refusal?.refused) {
    return scores.refusal.reason_code === 'not_in_records'
      ? 'Not found in museum records'
      : 'Could not verify an answer';
  }
  const unsupported = scores.unsupported_count ?? scores.sentence_support?.filter((sentence) => !sentence.supported).length ?? 0;
  if (
    message.pipeline?.integrity.passed === false ||
    unsupported > 0 ||
    scores.hallucination_check === 'Review needed' ||
    scores.hallucination_check === 'Likely unsupported'
  ) return 'Partly supported';
  if (message.pipeline?.path === 'corrective_rag_web') {
    return scores.hallucination_check === 'Passed' ? 'Backed by listed websites' : 'Partly supported';
  }
  if (message.pipeline?.integrity.passed === true && (scores.hallucination_check === 'Passed' || scores.sources?.structured)) {
    return 'Backed by the museum record';
  }
  return 'Partly supported';
}

/** Show a plain evidence summary first; keep numeric checks and sentence notes in the disclosure. */
export function EvaluationLine({ message }: { message: Message }) {
  if (!message.text) return null;
  const scores = message.scores;
  const pending = !scores && message.checking;
  const ready = scores?.status === 'ready';
  const sentences = scores?.sentence_support || [];
  const supported = scores?.supported_count ?? sentences.filter((sentence) => sentence.supported).length;
  const scored = scores?.scored_sentence_count ?? sentences.length;
  const unsupported = scores?.unsupported_count ?? (sentences.length ? sentences.filter((sentence) => !sentence.supported).length : scores?.unsupported_claims?.length);
  const integrity = message.pipeline?.integrity.passed;
  const label = trustLabel(message);
  const tone = label === 'Backed by the museum record' || label === 'Backed by listed websites'
    ? 'supported'
    : label === 'Not found in museum records' || label === 'Could not verify an answer' || label === 'Answer incomplete'
      ? 'caution'
      : 'review';

  return (
    <div className={`score-row visitor-evaluation visitor-evaluation-${tone}`} role="region" aria-label="Answer evaluation">
      <span className="visitor-trust-label">{label}</span>
      {!message.error && !message.stopped && <>
        <span className="visitor-inline-metric"><strong>Faithfulness</strong> {ready ? percent(scores?.faithfulness) : 'N/A'}</span>
        <span className="visitor-inline-metric"><strong>Est. accuracy</strong> {ready ? percent(scores?.estimated_accuracy) : 'N/A'}</span>
        <span className="visitor-inline-metric"><strong>Supported</strong> {ready && scored ? `${supported}/${scored}` : 'N/A'}</span>
        <span className="visitor-inline-metric"><strong>Unsupported</strong> {ready && scored ? unsupported ?? 0 : 'N/A'}</span>
        <span className="visitor-inline-metric"><strong>Integrity</strong> {integrity === true ? 'Passed' : integrity === false ? 'Failed' : 'N/A'}</span>
        <span className="visitor-inline-metric"><strong>Hallucination check</strong> {ready ? scores?.hallucination_check || 'N/A' : 'N/A'}</span>
      </>}
      {!message.error && !message.stopped && !pending && <details className="check-details visitor-evidence">
        <summary>How was this checked?</summary>
        <div className="check-body">
          <p>These automatic checks compare answer sentences with the sources shown. They can help you review an answer, but they do not guarantee that every detail is correct.</p>
          {!ready && <p>The full source check is not available for this answer.</p>}
          {sentences.length > 0 && <ul className="visitor-sentence-evidence">
            {sentences.map((sentence, index) => <li key={`${index}-${sentence.sentence}`}>
              <strong>{sentence.supported ? 'Found in the sources' : 'Not found in the sources'}</strong>
              <span>{sentence.sentence}</span>
            </li>)}
          </ul>}
        </div>
      </details>}
    </div>
  );
}
