import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import { getRawFileUrl } from '../../api/client';
import { openExternal } from '../../api/desktop';
import { useWorkspaceCore } from '../../state/workspaceStore';
import { CALLOUT_META, replaceWikilinksForDisplay, resolveVaultFile } from '../../utils/markdown';
import { isSafeImageSrc, safeUrlTransform, sanitizeMermaidSvg } from '../../utils/security';

let lastMermaidTheme: string | null = null;
let mermaidModulePromise: Promise<typeof import('mermaid')> | null = null;

function loadMermaid() {
  if (!mermaidModulePromise) {
    mermaidModulePromise = import('mermaid');
  }
  return mermaidModulePromise;
}

function MermaidBlock({ code, theme }: { code: string; theme: 'dark' | 'light' }) {
  const id = useId().replace(/:/g, '');
  const [svg, setSvg] = useState<string>('');
  const [err, setErr] = useState<string>('');
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    const mermaidTheme = theme === 'dark' ? 'dark' : 'default';
    loadMermaid()
      .then(({ default: mermaid }) => {
        if (!mountedRef.current) return;
        if (lastMermaidTheme !== mermaidTheme) {
          mermaid.initialize({
            startOnLoad: false,
            theme: mermaidTheme,
            securityLevel: 'strict',
          });
          lastMermaidTheme = mermaidTheme;
        }
        return mermaid
          .render(`mm_${id}_${Math.floor(Math.random() * 10000)}`, code)
          .then((res) => {
            if (mountedRef.current) {
              setSvg(sanitizeMermaidSvg(res.svg));
              setErr('');
            }
          });
      })
      .catch((e) => {
        if (mountedRef.current) setErr(String(e));
      });
    return () => {
      mountedRef.current = false;
    };
  }, [code, theme, id]);

  if (err) {
    return (
      <pre>
        <code>{code}</code>
      </pre>
    );
  }
  return <div className="mermaid-block" dangerouslySetInnerHTML={{ __html: svg }} />;
}

export function MarkdownReadingView({ body }: { body: string }) {
  const { files, openWikilink, setHoverPreview, scheduleCloseHoverPreview, theme } = useWorkspaceCore();
  const hoverTimer = useRef<number | null>(null);

  const processed = useMemo(() => replaceWikilinksForDisplay(body), [body]);

  const schedulePreview = useCallback(
    (target: string, e: React.MouseEvent) => {
      if (hoverTimer.current) window.clearTimeout(hoverTimer.current);
      const x = e.clientX;
      const y = e.clientY;
      hoverTimer.current = window.setTimeout(() => {
        setHoverPreview({ target, x, y });
      }, 260);
    },
    [setHoverPreview]
  );

  const cancelPreview = useCallback(() => {
    if (hoverTimer.current) window.clearTimeout(hoverTimer.current);
    scheduleCloseHoverPreview(220);
  }, [scheduleCloseHoverPreview]);

  const components = useMemo<Components>(
    () => ({
      a({ href, children, ...rest }) {
            if (href?.startsWith('wikilink:')) {
              const target = decodeURIComponent(href.slice('wikilink:'.length));
              return (
                <a
                  href={`#${target}`}
                  onClick={(e) => {
                    e.preventDefault();
                    void openWikilink(target, e.ctrlKey || e.metaKey ? { split: 'row' } : undefined);
                  }}
                  onMouseEnter={(e) => schedulePreview(target, e)}
                  onMouseLeave={cancelPreview}
                >
                  {children}
                </a>
              );
            }
            const safeHref = href ? safeUrlTransform(href) : '';
            return (
              <a
                href={safeHref || undefined}
                {...rest}
                onClick={(e) => {
                  if (safeHref && safeHref.startsWith('#')) return;
                  e.preventDefault();
                  if (safeHref && /^https?:\/\//i.test(safeHref)) {
                    void openExternal(safeHref);
                  }
                }}
              >
                {children}
              </a>
            );
          },
          img({ src, alt }) {
            if (!src || !isSafeImageSrc(src)) return <span>[{alt || 'blocked image'}]</span>;
            let resolvedSrc = src;
            if (src.startsWith('wikiembed:')) {
              const target = decodeURIComponent(src.slice('wikiembed:'.length));
              const match = resolveVaultFile(target, files);
              resolvedSrc = match ? getRawFileUrl(match.path) : '';
            } else if (!/^https?:|^data:/i.test(src)) {
              const match = resolveVaultFile(src, files);
              resolvedSrc = match ? getRawFileUrl(match.path) : '';
            }
            return resolvedSrc ? <img src={resolvedSrc} alt={alt || ''} loading="lazy" /> : <span>[{alt}]</span>;
          },
          code({ className, children, ...rest }) {
            const match = /language-mermaid/.exec(className || '');
            if (match) {
              return <MermaidBlock code={String(children).trim()} theme={theme} />;
            }
            return (
              <code className={className} {...rest}>
                {children}
              </code>
            );
          },
          blockquote({ children }) {
            // Detect Obsidian > [!TYPE] title callouts
            const arr = Array.isArray(children) ? children : [children];
            const firstEl = arr.find((c) => typeof c === 'object' && c !== null && 'props' in c) as
              | React.ReactElement<{ children?: React.ReactNode }>
              | undefined;
            const firstText =
              typeof firstEl?.props?.children === 'string'
                ? firstEl.props.children
                : Array.isArray(firstEl?.props?.children)
                  ? String(firstEl.props.children[0] ?? '')
                  : '';
            const m = firstText.match(/^\[!([a-zA-Z]+)\]\s*([^\n]*)/);
            if (m) {
              const typeKey = m[1].toLowerCase();
              const meta = CALLOUT_META[typeKey] || { label: m[1], colorVar: '120, 82, 238' };
              const titleText = m[2]?.trim() || meta.label;
              const restText = firstText.slice(m[0].length).trim();
              const remaining = arr.filter((c) => c !== firstEl);
              return (
                <div
                  className="callout-box"
                  style={{ '--callout-rgb': meta.colorVar } as React.CSSProperties}
                >
                  <div className="callout-title">{titleText}</div>
                  <div className="callout-content">
                    {restText && <p>{restText}</p>}
                    {remaining}
                  </div>
                </div>
              );
            }
            return <blockquote>{children}</blockquote>;
          },
        }),
    [files, openWikilink, schedulePreview, cancelPreview, theme]
  );

  return (
    <div className="reading-view">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        urlTransform={safeUrlTransform}
        components={components}
      >
        {processed}
      </ReactMarkdown>
    </div>
  );
}
