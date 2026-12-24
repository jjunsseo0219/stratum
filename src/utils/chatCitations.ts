export type CitationToken =
  | { type: 'text'; value: string }
  | { type: 'citation'; index: number };

const CITATION_RE = /\[(\d{1,2})\]/g;

/** Split assistant text into plain text segments and numeric inline citation markers like [1]. */
export function parseInlineCitations(text: string): CitationToken[] {
  if (!text) return [];
  const tokens: CitationToken[] = [];
  let lastIdx = 0;
  CITATION_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = CITATION_RE.exec(text)) !== null) {
    if (match.index > lastIdx) {
      tokens.push({ type: 'text', value: text.slice(lastIdx, match.index) });
    }
    const idx = Number(match[1]);
    if (Number.isFinite(idx) && idx > 0) {
      tokens.push({ type: 'citation', index: idx });
    } else {
      tokens.push({ type: 'text', value: match[0] });
    }
    lastIdx = match.index + match[0].length;
  }
  if (lastIdx < text.length) {
    tokens.push({ type: 'text', value: text.slice(lastIdx) });
  }
  return tokens;
}

export interface AtMentionMatch {
  query: string;
  start: number;
  end: number;
}

/** Detect an active `@query` mention immediately preceding the cursor position. */
export function extractAtMentionQuery(input: string, cursorPos: number): AtMentionMatch | null {
  const safeCursor = Math.max(0, Math.min(cursorPos, input.length));
  const before = input.slice(0, safeCursor);
  const atIdx = before.lastIndexOf('@');
  if (atIdx === -1) return null;
  if (atIdx > 0 && !/\s/.test(before[atIdx - 1])) return null;
  const query = before.slice(atIdx + 1);
  if (/\s/.test(query)) return null;
  return { query, start: atIdx, end: safeCursor };
}
