import { describe, expect, it } from 'vitest';
import { isSafeHandoffLink, isSafeImageSrc, safeUrlTransform, sanitizeMermaidSvg } from './security';

describe('security utils', () => {
  it('blocks dangerous URL schemes and allows safe schemes', () => {
    expect(safeUrlTransform('javascript:alert(1)')).toBe('');
    expect(safeUrlTransform('vbscript:msgbox(1)')).toBe('');
    expect(safeUrlTransform('data:text/html,<script>alert(1)</script>')).toBe('');
    expect(safeUrlTransform('file:///etc/passwd')).toBe('');
    expect(safeUrlTransform('https://example.com')).toBe('https://example.com');
    expect(safeUrlTransform('http://example.com/a')).toBe('http://example.com/a');
    expect(safeUrlTransform('mailto:user@example.com')).toBe('mailto:user@example.com');
    expect(safeUrlTransform('wikilink:Alpha%20Note')).toBe('wikilink:Alpha%20Note');
    expect(safeUrlTransform('wikiembed:img.png')).toBe('wikiembed:img.png');
    expect(safeUrlTransform('#heading')).toBe('#heading');
    expect(safeUrlTransform('./notes/a.md')).toBe('./notes/a.md');
  });

  it('blocks SVG data URIs while allowing raster images and vault embeds', () => {
    expect(isSafeImageSrc('data:image/svg+xml;base64,PHN2Zz4=')).toBe(false);
    expect(isSafeImageSrc('javascript:alert(1)')).toBe(false);
    expect(isSafeImageSrc('data:image/png;base64,iVBORw0KGgo=')).toBe(true);
    expect(isSafeImageSrc('wikiembed:chart.png')).toBe(true);
    expect(isSafeImageSrc('https://example.com/a.png')).toBe(true);
    expect(isSafeImageSrc('assets/pic.webp')).toBe(true);
  });

  it('sanitizes Mermaid SVG output via DOMPurify', () => {
    const dirty = '<svg onload="alert(1)"><script>alert(2)</script><rect width="10" height="10" onclick="alert(3)"/></svg>';
    const clean = sanitizeMermaidSvg(dirty);
    expect(clean).not.toContain('<script');
    expect(clean).not.toContain('onload');
    expect(clean).not.toContain('onclick');
    expect(clean).toContain('<rect');
  });

  it('validates handoff card links', () => {
    expect(isSafeHandoffLink('[[샘플 문서]]')).toBe(true);
    expect(isSafeHandoffLink('https://example.com/issue/1')).toBe(true);
    expect(isSafeHandoffLink('javascript:alert(1)')).toBe(false);
    expect(isSafeHandoffLink('file:///C:/Windows/System32/cmd.exe')).toBe(false);
  });
});
