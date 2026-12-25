import DOMPurify from 'dompurify';

const ALLOWED_URL_SCHEMES = new Set(['http:', 'https:', 'mailto:', 'wikilink:', 'wikiembed:']);
const SAFE_RASTER_DATA_IMAGE_RE = /^data:image\/(png|jpeg|jpg|webp|gif);base64,/i;

/**
 * Strict URL sanitizer for react-markdown urlTransform.
 * Allows http(s), mailto, internal wikilink/wikiembed schemes, relative paths, and #anchors.
 * Rejects javascript:, vbscript:, data:, file:, etc.
 */
export function safeUrlTransform(url: string): string {
  const raw = String(url ?? '').trim();
  if (!raw || /[\x00-\x1f\x7f]/.test(raw)) return '';
  if (raw.startsWith('#') || raw.startsWith('/') || raw.startsWith('./') || raw.startsWith('../')) {
    return raw;
  }
  const colonIdx = raw.indexOf(':');
  if (colonIdx === -1) {
    // Relative path without scheme
    return raw;
  }
  // Ensure the colon actually belongs to a URI scheme (not a query/path segment)
  const prefix = raw.slice(0, colonIdx + 1).toLowerCase();
  if (/^[a-z][a-z0-9+.-]*:$/.test(prefix)) {
    return ALLOWED_URL_SCHEMES.has(prefix) ? raw : '';
  }
  return raw;
}

/**
 * Check whether an image src is safe to render (blocks data:image/svg+xml and arbitrary schemes).
 */
export function isSafeImageSrc(src: string): boolean {
  const raw = String(src ?? '').trim();
  if (!raw || /[\x00-\x1f\x7f]/.test(raw)) return false;
  if (raw.startsWith('wikiembed:')) return true;
  if (/^https?:\/\//i.test(raw)) return true;
  if (SAFE_RASTER_DATA_IMAGE_RE.test(raw)) return true;
  // Relative vault path (reject any other explicit URI scheme like javascript:, data:, file:)
  return !/^[a-z][a-z0-9+.-]*:/i.test(raw);
}

/**
 * Defense-in-depth DOMPurify sanitization for Mermaid-generated SVG markup.
 */
export function sanitizeMermaidSvg(svg: string): string {
  if (!svg) return '';
  return DOMPurify.sanitize(svg, {
    USE_PROFILES: { svg: true, html: true },
    FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form'],
    FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover', 'onmouseout', 'onfocus', 'onblur'],
  });
}

/**
 * Validate a handoff Kanban card link before navigation (VERIFY-04).
 */
export function isSafeHandoffLink(link: string): boolean {
  const raw = String(link ?? '').trim();
  if (!raw) return false;
  if (/^\[\[[^\]]+\]\]$/.test(raw)) return true;
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}
