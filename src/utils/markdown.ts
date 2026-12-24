import yaml from 'js-yaml';
import type { VaultFileNode } from '../types/vault';

const FM_REGEX = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/;

function normalizeYamlValue(val: unknown): unknown {
  if (val instanceof Date && !Number.isNaN(val.getTime())) {
    const iso = val.toISOString();
    return iso.endsWith('T00:00:00.000Z') ? iso.slice(0, 10) : iso.replace('T', ' ').slice(0, 16);
  }
  if (Array.isArray(val)) return val.map(normalizeYamlValue);
  if (val && typeof val === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(val as Record<string, unknown>)) {
      out[k] = normalizeYamlValue(v);
    }
    return out;
  }
  return val;
}

export function parseFrontmatter(raw: string): {
  data: Record<string, unknown>;
  body: string;
  hasFrontmatter: boolean;
} {
  const m = raw.match(FM_REGEX);
  if (!m) return { data: {}, body: raw, hasFrontmatter: false };
  const body = raw.slice(m[0].length);
  try {
    const loaded = yaml.load(m[1]);
    if (loaded && typeof loaded === 'object' && !Array.isArray(loaded)) {
      return { data: normalizeYamlValue(loaded) as Record<string, unknown>, body, hasFrontmatter: true };
    }
  } catch {
    // fallback line parse
    const out: Record<string, unknown> = {};
    for (const line of m[1].split(/\r?\n/)) {
      const idx = line.indexOf(':');
      if (idx === -1) continue;
      const k = line.slice(0, idx).trim();
      const v = line.slice(idx + 1).trim().replace(/^["']|["']$/g, '');
      if (k) out[k] = v;
    }
    return { data: out, body, hasFrontmatter: true };
  }
  return { data: {}, body, hasFrontmatter: true };
}

export function serializeFrontmatter(data: Record<string, unknown>, body: string): string {
  const keys = Object.keys(data).filter((k) => data[k] !== undefined);
  if (keys.length === 0) return body;
  const dumped = yaml
    .dump(data, { lineWidth: 1000, quotingType: '"', noRefs: true })
    .trimEnd();
  return `---\n${dumped}\n---\n\n${body.replace(/^\n+/, '')}`;
}

export interface ParsedWikilink {
  target: string;
  heading: string;
  alias: string;
  raw: string;
  embed: boolean;
}

export function parseWikilinkInner(inner: string, embed = false): ParsedWikilink {
  let left = inner;
  let alias = '';
  const pipeIdx = inner.indexOf('|');
  if (pipeIdx !== -1) {
    left = inner.slice(0, pipeIdx);
    alias = inner.slice(pipeIdx + 1).trim();
  }
  let target = left.trim();
  let heading = '';
  const hashIdx = left.indexOf('#');
  if (hashIdx !== -1) {
    target = left.slice(0, hashIdx).trim();
    heading = left.slice(hashIdx + 1).trim();
  }
  return { target, heading, alias, raw: inner.trim(), embed };
}

export function resolveVaultFile(target: string, files: VaultFileNode[]): VaultFileNode | null {
  const cleaned = target.replace(/\\/g, '/').trim();
  if (!cleaned) return null;
  const withoutMd = cleaned.toLowerCase().endsWith('.md') ? cleaned.slice(0, -3) : cleaned;
  const lowFull = withoutMd.toLowerCase();
  const baseLow = lowFull.split('/').pop() || lowFull;

  // 1. Exact relative path match (with or without .md)
  for (const f of files) {
    const fNoExt = f.path.toLowerCase().endsWith('.md') ? f.path.slice(0, -3).toLowerCase() : f.path.toLowerCase();
    if (fNoExt === lowFull || f.path.toLowerCase() === cleaned.toLowerCase()) return f;
  }
  // 2. Exact stem or filename match
  for (const f of files) {
    if (f.stem.toLowerCase() === baseLow || f.name.toLowerCase() === baseLow) return f;
  }
  return null;
}

export function fuzzyScore(query: string, text: string): number {
  const q = query.trim().toLowerCase();
  if (!q) return 1;
  const t = text.toLowerCase();
  if (t === q) return 1000;
  if (t.startsWith(q)) return 600 - (t.length - q.length) * 0.5;
  const idx = t.indexOf(q);
  if (idx !== -1) return 400 - idx * 0.6 - (t.length - q.length) * 0.1;

  // Subsequence fuzzy match
  let qi = 0;
  let score = 0;
  let streak = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti++) {
    if (t[ti] === q[qi]) {
      streak++;
      score += 10 + streak * 4;
      qi++;
    } else {
      streak = 0;
    }
  }
  return qi === q.length ? score : 0;
}

export const CALLOUT_META: Record<string, { label: string; colorVar: string }> = {
  abstract: { label: 'Abstract', colorVar: '0, 191, 188' },
  summary: { label: 'Summary', colorVar: '0, 191, 188' },
  tldr: { label: 'TL;DR', colorVar: '0, 191, 188' },
  note: { label: 'Note', colorVar: '8, 109, 221' },
  info: { label: 'Info', colorVar: '8, 109, 221' },
  todo: { label: 'Todo', colorVar: '8, 109, 221' },
  tip: { label: 'Tip', colorVar: '0, 191, 188' },
  hint: { label: 'Hint', colorVar: '0, 191, 188' },
  important: { label: 'Important', colorVar: '120, 82, 238' },
  success: { label: 'Success', colorVar: '8, 185, 78' },
  check: { label: 'Check', colorVar: '8, 185, 78' },
  done: { label: 'Done', colorVar: '8, 185, 78' },
  question: { label: 'Question', colorVar: '236, 117, 0' },
  warning: { label: 'Warning', colorVar: '236, 117, 0' },
  caution: { label: 'Caution', colorVar: '236, 117, 0' },
  attention: { label: 'Attention', colorVar: '236, 117, 0' },
  failure: { label: 'Failure', colorVar: '233, 49, 71' },
  danger: { label: 'Danger', colorVar: '233, 49, 71' },
  error: { label: 'Error', colorVar: '233, 49, 71' },
  bug: { label: 'Bug', colorVar: '233, 49, 71' },
  example: { label: 'Example', colorVar: '120, 82, 238' },
  quote: { label: 'Quote', colorVar: '158, 158, 158' },
  cite: { label: 'Cite', colorVar: '158, 158, 158' },
};

export function replaceWikilinksForDisplay(md: string): string {
  // Turn [[target|alias]] into safe markdown link [alias](wikilink:target) and ![[img]] into ![img](wikiembed:img)
  const fenceRegex = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)/g;
  const parts = md.split(fenceRegex);
  return parts
    .map((part, idx) => {
      if (idx % 2 === 1) return part; // inside code
      return part.replace(/(!?)\[\[([^\r\n]+?)\]\](?!\])/g, (_m, bang, inner) => {
        const parsed = parseWikilinkInner(inner, bang === '!');
        const label = parsed.alias || (parsed.heading ? `${parsed.target} › ${parsed.heading}` : parsed.target);
        const enc = encodeURIComponent(parsed.heading ? `${parsed.target}#${parsed.heading}` : parsed.target);
        if (parsed.embed) {
          const isImg = /\.(png|jpe?g|webp|gif|svg)$/i.test(parsed.target);
          if (isImg) return `![${label}](wikiembed:${enc})`;
          return `[📎 ${label}](wikilink:${enc})`;
        }
        return `[${label}](wikilink:${enc})`;
      });
    })
    .join('');
}

export function extractLineCountLabel(path: string): string {
  return path.split('/').pop()?.replace(/\.md$/i, '') || path;
}
