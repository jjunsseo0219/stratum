import type { PaneLeaf, PaneNode } from '../../types/vault';

export function uid(prefix: string): string {
  return `${prefix}_${Math.random().toString(36).slice(2, 9)}`;
}

export function createEmptyLeaf(): PaneLeaf {
  return { type: 'leaf', id: uid('pane'), tabs: [], activeTabId: null };
}

export function findLeaf(node: PaneNode, paneId: string): PaneLeaf | null {
  if (node.type === 'leaf') return node.id === paneId ? node : null;
  return findLeaf(node.children[0], paneId) || findLeaf(node.children[1], paneId);
}

export function firstLeaf(node: PaneNode): PaneLeaf {
  if (node.type === 'leaf') return node;
  return firstLeaf(node.children[0]);
}

export function updateLeaf(node: PaneNode, paneId: string, fn: (leaf: PaneLeaf) => PaneLeaf): PaneNode {
  if (node.type === 'leaf') return node.id === paneId ? fn(node) : node;
  return {
    ...node,
    children: [updateLeaf(node.children[0], paneId, fn), updateLeaf(node.children[1], paneId, fn)],
  };
}

export function splitLeafNode(
  node: PaneNode,
  paneId: string,
  direction: 'row' | 'column',
  newLeaf: PaneLeaf
): PaneNode {
  if (node.type === 'leaf') {
    if (node.id !== paneId) return node;
    return {
      type: 'split',
      id: uid('split'),
      direction,
      children: [node, newLeaf],
      ratio: 0.5,
    };
  }
  return {
    ...node,
    children: [
      splitLeafNode(node.children[0], paneId, direction, newLeaf),
      splitLeafNode(node.children[1], paneId, direction, newLeaf),
    ],
  };
}

export function removeLeafNode(node: PaneNode, paneId: string): PaneNode | null {
  if (node.type === 'leaf') return node.id === paneId ? null : node;
  const left = removeLeafNode(node.children[0], paneId);
  const right = removeLeafNode(node.children[1], paneId);
  if (!left) return right;
  if (!right) return left;
  return { ...node, children: [left, right] };
}

export function updateSplitRatio(node: PaneNode, splitId: string, ratio: number): PaneNode {
  if (node.type === 'leaf') return node;
  if (node.id === splitId) return { ...node, ratio: Math.max(0.2, Math.min(0.8, ratio)) };
  return {
    ...node,
    children: [updateSplitRatio(node.children[0], splitId, ratio), updateSplitRatio(node.children[1], splitId, ratio)],
  };
}

export function hasOpenMarkdownPath(node: PaneNode, target: string): boolean {
  if (node.type === 'leaf') return node.tabs.some((t) => t.kind === 'markdown' && t.path === target);
  return hasOpenMarkdownPath(node.children[0], target) || hasOpenMarkdownPath(node.children[1], target);
}

export function extractGraphSignature(content: string): string {
  const fmMatch = content.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/);
  const fm = fmMatch ? fmMatch[1] : '';
  const body = fmMatch ? content.slice(fmMatch[0].length) : content;
  const h1Match = body.match(/^#\s+(.+?)\s*$/m);
  const h1 = h1Match ? h1Match[1].trim() : '';
  const links = Array.from(
    new Set(Array.from(body.matchAll(/\[\[([^\]|#]+)/g), (m) => m[1].trim().toLowerCase()))
  ).sort();
  const tags = Array.from(
    new Set(Array.from(body.matchAll(/(?:^|\s)#([^\s#\[\],.;:!?()]+)/g), (m) => m[1].trim().toLowerCase()))
  ).sort();
  return `${fm}\x00${h1}\x00${links.join('\x01')}\x00${tags.join('\x01')}`;
}

export function hasGraphRelevantChange(prevContent: string, nextContent: string): boolean {
  return extractGraphSignature(prevContent) !== extractGraphSignature(nextContent);
}
