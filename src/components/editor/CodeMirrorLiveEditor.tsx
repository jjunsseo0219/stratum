import { useEffect, useRef } from 'react';
import {
  autocompletion,
  completionKeymap,
  type CompletionContext,
} from '@codemirror/autocomplete';
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands';
import { markdown, markdownLanguage } from '@codemirror/lang-markdown';
import { foldGutter, foldKeymap, syntaxHighlighting, HighlightStyle } from '@codemirror/language';
import { searchKeymap } from '@codemirror/search';
import { EditorState, RangeSetBuilder, type Extension } from '@codemirror/state';
import {
  Decoration,
  EditorView,
  ViewPlugin,
  WidgetType,
  keymap,
  type DecorationSet,
  type ViewUpdate,
} from '@codemirror/view';
import { tags as t } from '@lezer/highlight';
import katex from 'katex';
import type { VaultFileNode } from '../../types/vault';
import { fuzzyScore } from '../../utils/markdown';

interface Props {
  value: string;
  mode: 'live' | 'source';
  files: VaultFileNode[];
  onChange: (next: string) => void;
  onWikilinkClick: (target: string, split?: boolean) => void;
  onWikilinkHover: (target: string | null, x: number, y: number) => void;
  jumpLine?: { line: number; nonce: number } | null;
  insertRequest?: { text: string; nonce: number } | null;
}

class CheckboxWidget extends WidgetType {
  constructor(private checked: boolean, private pos: number) {
    super();
  }
  toDOM(view: EditorView) {
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = this.checked;
    input.className = 'cm-lp-checkbox';
    input.addEventListener('mousedown', (e) => {
      e.preventDefault();
      const ch = this.checked ? ' ' : 'x';
      view.dispatch({ changes: { from: this.pos, to: this.pos + 1, insert: ch } });
    });
    return input;
  }
  eq(other: CheckboxWidget) {
    return other.checked === this.checked && other.pos === this.pos;
  }
}

class InlineMathWidget extends WidgetType {
  constructor(private tex: string) {
    super();
  }
  toDOM() {
    const span = document.createElement('span');
    span.className = 'cm-lp-math';
    try {
      katex.render(this.tex, span, { throwOnError: false, displayMode: false });
    } catch {
      span.textContent = `$${this.tex}$`;
    }
    return span;
  }
  eq(other: InlineMathWidget) {
    return other.tex === this.tex;
  }
}

function createLivePreviewPlugin(
  onWikilinkClick: (target: string, split?: boolean) => void,
  onWikilinkHover: (target: string | null, x: number, y: number) => void
) {
  return ViewPlugin.fromClass(
    class {
      decorations: DecorationSet;
      constructor(view: EditorView) {
        this.decorations = this.build(view);
      }
      update(update: ViewUpdate) {
        // Critical Korean IME guard: never rebuild replace decorations mid-composition
        if (update.view.composing) return;
        if (update.docChanged || update.selectionSet || update.viewportChanged) {
          this.decorations = this.build(update.view);
        }
      }
      build(view: EditorView): DecorationSet {
        const builder = new RangeSetBuilder<Decoration>();
        const activeLines = new Set<number>();
        for (const r of view.state.selection.ranges) {
          const fromLn = view.state.doc.lineAt(r.from).number;
          const toLn = view.state.doc.lineAt(r.to).number;
          for (let ln = fromLn; ln <= toLn; ln++) activeLines.add(ln);
        }

        const decoItems: { from: number; to: number; deco: Decoration }[] = [];
        let inFence = false;

        for (const { from, to } of view.visibleRanges) {
          let pos = from;
          while (pos <= to) {
            const line = view.state.doc.lineAt(pos);
            const text = line.text;
            const isActive = activeLines.has(line.number);

            if (/^\s*(```|~~~)/.test(text)) {
              inFence = !inFence;
              decoItems.push({ from: line.from, to: line.from, deco: Decoration.line({ class: 'cm-lp-fence' }) });
              pos = line.to + 1;
              continue;
            }
            if (inFence) {
              decoItems.push({ from: line.from, to: line.from, deco: Decoration.line({ class: 'cm-lp-fence' }) });
              pos = line.to + 1;
              continue;
            }

            // Callout line styling
            const calloutMatch = text.match(/^>\s*\[!([a-zA-Z]+)\]/);
            if (calloutMatch) {
              const kind = calloutMatch[1].toLowerCase();
              const cls = ['warning', 'caution', 'attention', 'question'].includes(kind)
                ? 'cm-lp-callout-warn'
                : ['danger', 'error', 'failure', 'bug'].includes(kind)
                  ? 'cm-lp-callout-danger'
                  : 'cm-lp-callout';
              decoItems.push({ from: line.from, to: line.from, deco: Decoration.line({ class: cls }) });
            } else if (/^>\s*/.test(text) && line.number > 1) {
              const prev = view.state.doc.line(line.number - 1).text;
              if (/^>\s*\[!/.test(prev)) {
                decoItems.push({ from: line.from, to: line.from, deco: Decoration.line({ class: 'cm-lp-callout' }) });
              }
            }

            // Headings
            const hm = text.match(/^(#{1,6})(\s+)/);
            if (hm) {
              const lvl = Math.min(4, hm[1].length);
              decoItems.push({ from: line.from, to: line.from, deco: Decoration.line({ class: `cm-lp-h${lvl}` }) });
              if (!isActive) {
                decoItems.push({
                  from: line.from,
                  to: line.from + hm[0].length,
                  deco: Decoration.replace({}),
                });
              } else {
                decoItems.push({
                  from: line.from,
                  to: line.from + hm[1].length,
                  deco: Decoration.mark({ class: 'cm-lp-syntax' }),
                });
              }
            }

            // Task checkbox
            const cbMatch = text.match(/^(\s*[-*+]\s+)\[([ xX])\](\s+)/);
            if (cbMatch && !isActive) {
              const start = line.from + cbMatch[1].length;
              const checkPos = start + 1;
              decoItems.push({
                from: start,
                to: start + 3,
                deco: Decoration.replace({
                  widget: new CheckboxWidget(cbMatch[2].toLowerCase() === 'x', checkPos),
                }),
              });
            }

            // Inline bold **text**
            for (const m of text.matchAll(/\*\*([^*\n]+)\*\*/g)) {
              const s = line.from + (m.index ?? 0);
              const e = s + m[0].length;
              if (!isActive) {
                decoItems.push({ from: s, to: s + 2, deco: Decoration.replace({}) });
                decoItems.push({ from: s + 2, to: e - 2, deco: Decoration.mark({ class: 'cm-lp-strong' }) });
                decoItems.push({ from: e - 2, to: e, deco: Decoration.replace({}) });
              } else {
                decoItems.push({ from: s + 2, to: e - 2, deco: Decoration.mark({ class: 'cm-lp-strong' }) });
              }
            }

            // Inline italic *text* (single asterisk, excluding **)
            for (const m of text.matchAll(/(?<!\*)\*([^*\n]+)\*(?!\*)/g)) {
              const s = line.from + (m.index ?? 0);
              const e = s + m[0].length;
              if (!isActive) {
                decoItems.push({ from: s, to: s + 1, deco: Decoration.replace({}) });
                decoItems.push({ from: s + 1, to: e - 1, deco: Decoration.mark({ class: 'cm-lp-em' }) });
                decoItems.push({ from: e - 1, to: e, deco: Decoration.replace({}) });
              } else {
                decoItems.push({ from: s + 1, to: e - 1, deco: Decoration.mark({ class: 'cm-lp-em' }) });
              }
            }

            // Inline strikethrough ~~text~~
            for (const m of text.matchAll(/~~([^~\n]+)~~/g)) {
              const s = line.from + (m.index ?? 0);
              const e = s + m[0].length;
              decoItems.push({ from: s + 2, to: e - 2, deco: Decoration.mark({ class: 'cm-lp-strike' }) });
            }

            // Inline code `code`
            for (const m of text.matchAll(/`([^`\n]+)`/g)) {
              const s = line.from + (m.index ?? 0);
              const e = s + m[0].length;
              decoItems.push({ from: s, to: e, deco: Decoration.mark({ class: 'cm-lp-code' }) });
            }

            // Wikilinks [[target|alias]] (supports nested single brackets like [[[1-2 국어 중간] 시험지 원문]])
            for (const m of text.matchAll(/!?\[\[([^\r\n]+?)\]\](?!\])/g)) {
              const s = line.from + (m.index ?? 0);
              const e = s + m[0].length;
              const inner = m[1];
              const isEmbed = m[0].startsWith('!');
              const openLen = isEmbed ? 3 : 2;
              const pipeIdx = inner.indexOf('|');
              const attr = { 'data-wikilink': inner, title: 'Ctrl+클릭으로 열기' };
              if (!isActive && !isEmbed) {
                if (pipeIdx !== -1) {
                  decoItems.push({ from: s, to: s + openLen + pipeIdx + 1, deco: Decoration.replace({}) });
                  decoItems.push({
                    from: s + openLen + pipeIdx + 1,
                    to: e - 2,
                    deco: Decoration.mark({ class: 'cm-lp-wikilink', attributes: attr }),
                  });
                } else {
                  decoItems.push({ from: s, to: s + openLen, deco: Decoration.replace({}) });
                  decoItems.push({
                    from: s + openLen,
                    to: e - 2,
                    deco: Decoration.mark({ class: 'cm-lp-wikilink', attributes: attr }),
                  });
                }
                decoItems.push({ from: e - 2, to: e, deco: Decoration.replace({}) });
              } else {
                decoItems.push({
                  from: s,
                  to: e,
                  deco: Decoration.mark({ class: 'cm-lp-wikilink', attributes: attr }),
                });
              }
            }

            // Inline tags (#tag)
            if (!hm) {
              for (const m of text.matchAll(/(?:^|\s)(#[^\s#\[\],.;:!?()]+)/g)) {
                const fullStart = line.from + (m.index ?? 0);
                const hashOffset = m[0].indexOf('#');
                const s = fullStart + hashOffset;
                const e = s + m[1].length;
                if (!/^#\d+$/.test(m[1])) {
                  decoItems.push({ from: s, to: e, deco: Decoration.mark({ class: 'cm-lp-tag' }) });
                }
              }
            }

            // Inline KaTeX $...$
            if (!isActive) {
              for (const m of text.matchAll(/(?<!\$)\$(?!\$)([^$\n]+?)(?<!\$)\$(?!\$)/g)) {
                const s = line.from + (m.index ?? 0);
                const e = s + m[0].length;
                decoItems.push({
                  from: s,
                  to: e,
                  deco: Decoration.replace({ widget: new InlineMathWidget(m[1]) }),
                });
              }
            }

            pos = line.to + 1;
          }
        }

        // Sort decorations strictly for RangeSetBuilder
        decoItems.sort((a, b) => a.from - b.from || a.to - b.to || (a.deco.spec.side ?? 0) - (b.deco.spec.side ?? 0));
        let lastFrom = -1;
        let lastTo = -1;
        for (const item of decoItems) {
          const isLine = item.deco.spec.class && item.from === item.to && !item.deco.spec.widget;
          if (!isLine && item.from < lastTo && item.from >= lastFrom) {
            // Skip overlapping replace/mark ranges safely
            continue;
          }
          try {
            builder.add(item.from, item.to, item.deco);
            if (!isLine) {
              lastFrom = item.from;
              lastTo = Math.max(lastTo, item.to);
            }
          } catch {
            // ignore illegal overlapping decoration
          }
        }
        return builder.finish();
      }
    },
    {
      decorations: (v) => v.decorations,
      eventHandlers: {
        mousedown(event) {
          const el = (event.target as HTMLElement)?.closest?.('[data-wikilink]') as HTMLElement | null;
          if (el && (event.ctrlKey || event.metaKey || event.altKey)) {
            const target = el.getAttribute('data-wikilink');
            if (target) {
              event.preventDefault();
              onWikilinkClick(target, event.shiftKey);
              return true;
            }
          }
          return false;
        },
        mousemove(event) {
          const el = (event.target as HTMLElement)?.closest?.('[data-wikilink]') as HTMLElement | null;
          if (el) {
            const target = el.getAttribute('data-wikilink');
            if (target) onWikilinkHover(target, event.clientX, event.clientY);
          } else {
            onWikilinkHover(null, 0, 0);
          }
          return false;
        },
      },
    }
  );
}

const sourceHighlight = HighlightStyle.define([
  { tag: t.heading, fontWeight: '700', color: 'var(--text-bright)' },
  { tag: t.strong, fontWeight: '700', color: 'var(--text-bright)' },
  { tag: t.emphasis, fontStyle: 'italic' },
  { tag: t.link, color: 'var(--color-lavender)' },
  { tag: t.monospace, fontFamily: 'var(--font-mono)', color: 'rgb(var(--color-cyan-rgb))' },
  { tag: t.meta, color: 'var(--text-faint)' },
]);

export function CodeMirrorLiveEditor({
  value,
  mode,
  files,
  onChange,
  onWikilinkClick,
  onWikilinkHover,
  jumpLine,
  insertRequest,
}: Props) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<EditorView | null>(null);
  const filesRef = useRef(files);
  const onChangeRef = useRef(onChange);
  const onClickRef = useRef(onWikilinkClick);
  const onHoverRef = useRef(onWikilinkHover);
  const externalValueRef = useRef(value);

  filesRef.current = files;
  onChangeRef.current = onChange;
  onClickRef.current = onWikilinkClick;
  onHoverRef.current = onWikilinkHover;

  useEffect(() => {
    if (!hostRef.current) return;

    const wikilinkComplete = (context: CompletionContext) => {
      const m = context.matchBefore(/\[\[(?:(?!\]\])[^\n])*/);
      if (!m) return null;
      const typed = m.text.slice(2).trim();
      const options = filesRef.current
        .filter((f) => f.kind === 'markdown')
        .map((f) => ({ f, score: typed ? fuzzyScore(typed, f.stem) : 1 }))
        .filter((x) => x.score > 0)
        .sort((a, b) => b.score - a.score)
        .slice(0, 18)
        .map((x) => ({
          label: x.f.stem,
          detail: x.f.category,
          apply: `${x.f.stem}]]`,
        }));
      return {
        from: m.from + 2,
        options,
      };
    };

    const wrapSelection = (marker: string) => (view: EditorView): boolean => {
      const sel = view.state.selection.main;
      const selected = view.state.doc.sliceString(sel.from, sel.to);
      if (selected) {
        if (selected.startsWith(marker) && selected.endsWith(marker) && selected.length >= marker.length * 2) {
          const unwrapped = selected.slice(marker.length, selected.length - marker.length);
          view.dispatch({
            changes: { from: sel.from, to: sel.to, insert: unwrapped },
            selection: { anchor: sel.from, head: sel.from + unwrapped.length },
          });
        } else {
          view.dispatch({
            changes: { from: sel.from, to: sel.to, insert: `${marker}${selected}${marker}` },
            selection: { anchor: sel.from + marker.length, head: sel.to + marker.length },
          });
        }
      } else {
        view.dispatch({
          changes: { from: sel.from, to: sel.from, insert: `${marker}${marker}` },
          selection: { anchor: sel.from + marker.length },
        });
      }
      return true;
    };

    const exts: Extension[] = [
      EditorView.lineWrapping,
      history(),
      foldGutter(),
      syntaxHighlighting(sourceHighlight),
      markdown({ base: markdownLanguage }),
      autocompletion({ override: [wikilinkComplete] }),
      keymap.of([
        { key: 'Mod-b', run: wrapSelection('**') },
        { key: 'Mod-i', run: wrapSelection('*') },
        ...defaultKeymap,
        ...historyKeymap,
        ...completionKeymap,
        ...foldKeymap,
        ...searchKeymap,
      ]),
      EditorView.updateListener.of((u) => {
        if (u.docChanged) {
          const next = u.state.doc.toString();
          externalValueRef.current = next;
          onChangeRef.current(next);
        }
      }),
    ];

    if (mode === 'live') {
      exts.push(
        createLivePreviewPlugin(
          (target, split) => onClickRef.current(target, split),
          (target, x, y) => onHoverRef.current(target, x, y)
        )
      );
    }

    const view = new EditorView({
      state: EditorState.create({ doc: value, extensions: exts }),
      parent: hostRef.current,
    });
    viewRef.current = view;
    externalValueRef.current = value;

    return () => {
      view.destroy();
      viewRef.current = null;
    };
  }, [mode]);

  // Sync external updates (e.g., Properties edit or Recovery restore)
  useEffect(() => {
    const view = viewRef.current;
    if (!view || view.composing) return;
    if (value !== externalValueRef.current) {
      const cur = view.state.doc.toString();
      if (cur !== value) {
        externalValueRef.current = value;
        view.dispatch({ changes: { from: 0, to: cur.length, insert: value } });
      }
    }
  }, [value]);

  // Jump to line (Outline / Backlinks / Search hit)
  useEffect(() => {
    const view = viewRef.current;
    if (!view || !jumpLine) return;
    const targetLn = Math.max(1, Math.min(view.state.doc.lines, jumpLine.line));
    const lineInfo = view.state.doc.line(targetLn);
    view.dispatch({
      selection: { anchor: lineInfo.from },
      effects: EditorView.scrollIntoView(lineInfo.from, { y: 'center' }),
    });
    view.focus();
  }, [jumpLine?.nonce]);

  // Insert wikilink suggestion from Right Inspector AI panel
  useEffect(() => {
    const view = viewRef.current;
    if (!view || !insertRequest) return;
    const pos = view.state.selection.main.head;
    view.dispatch({
      changes: { from: pos, to: pos, insert: insertRequest.text },
      selection: { anchor: pos + insertRequest.text.length },
    });
    view.focus();
  }, [insertRequest?.nonce]);

  return <div ref={hostRef} style={{ minHeight: 380 }} />;
}
