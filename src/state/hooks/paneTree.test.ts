import { describe, expect, it } from 'vitest';
import type { PaneLeaf, PaneNode } from '../../types/vault';
import {
  createEmptyLeaf,
  extractGraphSignature,
  findLeaf,
  firstLeaf,
  hasGraphRelevantChange,
  hasOpenMarkdownPath,
  removeLeafNode,
  splitLeafNode,
  updateLeaf,
  updateSplitRatio,
} from './paneTree';

describe('paneTree helpers', () => {
  it('supports splitting, locating, updating, resizing, and removing panes', () => {
    const leafA = createEmptyLeaf();
    const leafB: PaneLeaf = {
      type: 'leaf',
      id: 'pane_b',
      tabs: [
        {
          id: 'tab_1',
          kind: 'markdown',
          path: 'notes/Alpha.md',
          title: 'Alpha',
          history: [{ kind: 'markdown', path: 'notes/Alpha.md', title: 'Alpha' }],
          historyIdx: 0,
        },
      ],
      activeTabId: 'tab_1',
    };

    const split = splitLeafNode(leafA, leafA.id, 'row', leafB);
    expect(split.type).toBe('split');
    expect(firstLeaf(split).id).toBe(leafA.id);
    expect(findLeaf(split, 'pane_b')?.tabs[0].path).toBe('notes/Alpha.md');
    expect(hasOpenMarkdownPath(split, 'notes/Alpha.md')).toBe(true);
    expect(hasOpenMarkdownPath(split, 'notes/Missing.md')).toBe(false);

    const clamped = updateSplitRatio(split, split.id, 0.99);
    expect(clamped.type === 'split' ? clamped.ratio : -1).toBe(0.8);

    const updated = updateLeaf(split, leafA.id, (l) => ({ ...l, activeTabId: 'custom' }));
    expect(findLeaf(updated, leafA.id)?.activeTabId).toBe('custom');

    const collapsed: PaneNode | null = removeLeafNode(updated, leafA.id);
    expect(collapsed?.type).toBe('leaf');
    expect(collapsed?.id).toBe('pane_b');
    expect(removeLeafNode(leafA, leafA.id)).toBeNull();
  });

  it('detects graph-relevant changes across frontmatter, headings, wikilinks, and tags', () => {
    const base = '---\ntitle: "A"\n---\n# Heading\nBody text with [[Target]] and #tag1.';
    const proseOnly = '---\ntitle: "A"\n---\n# Heading\nEdited body text with [[Target]] and #tag1.';
    const addedLink = '---\ntitle: "A"\n---\n# Heading\nBody text with [[Target]] and [[Other]] #tag1.';
    const addedTag = '---\ntitle: "A"\n---\n# Heading\nBody text with [[Target]] and #tag1 #tag2.';
    const changedTitle = '---\ntitle: "B"\n---\n# Heading\nBody text with [[Target]] and #tag1.';

    expect(extractGraphSignature(base)).toBe(extractGraphSignature(proseOnly));
    expect(hasGraphRelevantChange(base, proseOnly)).toBe(false);
    expect(hasGraphRelevantChange(base, addedLink)).toBe(true);
    expect(hasGraphRelevantChange(base, addedTag)).toBe(true);
    expect(hasGraphRelevantChange(base, changedTitle)).toBe(true);
  });
});
