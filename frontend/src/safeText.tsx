import React from 'react';
import type { SentenceSupport } from './ArtifactPage';

function isSafeHttpUrl(raw: string): string | null {
  try {
    const parsed = new URL(raw);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

const TOKEN_RE = /\[([^\]]+)\]\(([^)]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;!?])/gi;

/** Render plain text and safe http(s) links only; reject javascript:/data: and raw HTML. */
export function SafeText({ text }: { text: string }) {
  const parts: React.ReactNode[] = [];
  let last = 0;
  let idx = 0;
  for (const m of text.matchAll(TOKEN_RE)) {
    const start = m.index ?? 0;
    if (start > last) {
      parts.push(text.slice(last, start));
    }
    if (m[1] !== undefined && m[2] !== undefined) {
      const safe = isSafeHttpUrl(m[2].trim());
      if (safe) {
        parts.push(
          <a key={idx++} className="web-source-link" href={safe} target="_blank" rel="noopener noreferrer">
            {m[1]}
          </a>,
        );
      } else {
        parts.push(m[1]);
      }
    } else if (m[3] !== undefined) {
      const safe = isSafeHttpUrl(m[3]);
      if (safe) {
        parts.push(
          <a key={idx++} className="web-source-link" href={safe} target="_blank" rel="noopener noreferrer">
            {m[3]}
          </a>,
        );
      } else {
        parts.push(m[3]);
      }
    }
    last = start + m[0].length;
  }
  if (last < text.length) {
    parts.push(text.slice(last));
  }
  return <span className="bubble-text">{parts}</span>;
}

/** Add an explicit text label and outline to any claim the scorer did not support. */
export function SupportedText({ text, sentences = [] }: { text: string; sentences?: SentenceSupport[] }) {
  const tokens = [...text.matchAll(/[\p{L}\p{N}]+/gu)].map((m) => ({ word: m[0].toLocaleLowerCase(), start: m.index ?? 0, end: (m.index ?? 0) + m[0].length }));
  const ranges: { start: number; end: number }[] = [];
  for (const claim of sentences.filter((s) => !s.supported)) {
    const wanted = [...claim.sentence.matchAll(/[\p{L}\p{N}]+/gu)].map((m) => m[0].toLocaleLowerCase());
    if (!wanted.length) continue;
    for (let i = 0; i <= tokens.length - wanted.length; i++) {
      if (wanted.every((word, n) => tokens[i + n].word === word)) {
        ranges.push({ start: tokens[i].start, end: tokens[i + wanted.length - 1].end });
        break;
      }
    }
  }
  ranges.sort((a, b) => a.start - b.start);
  if (!ranges.length) return <SafeText text={text} />;
  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  ranges.forEach((range, i) => {
    if (range.start < cursor) return;
    if (range.start > cursor) nodes.push(<SafeText key={`plain-${i}`} text={text.slice(cursor, range.start)} />);
    nodes.push(<span className="unsupported-answer" key={`unsupported-${i}`}><strong className="unsupported-marker">⚠ Unsupported claim: </strong><SafeText text={text.slice(range.start, range.end)} /></span>);
    cursor = range.end;
  });
  if (cursor < text.length) nodes.push(<SafeText key="plain-tail" text={text.slice(cursor)} />);
  return <span className="bubble-text">{nodes}</span>;
}
