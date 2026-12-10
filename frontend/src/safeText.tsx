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

/** Keep visitor wording simple; detailed sentence checks are shown once in the answer disclosure. */
export function SupportedText({ text, sentences = [] }: { text: string; sentences?: SentenceSupport[] }) {
  void sentences;
  return <SafeText text={text} />;
}
