import { describe, expect, it } from 'vitest';
import {
  fuzzyScore,
  parseFrontmatter,
  parseWikilinkInner,
  replaceWikilinksForDisplay,
  resolveVaultFile,
  serializeFrontmatter,
} from './markdown';
import type { VaultFileNode } from '../types/vault';

describe('markdown utilities', () => {
  it('roundtrips YAML frontmatter safely', () => {
    const raw = '---\ntitle: "테스트 노트"\ncategory: "프로젝트"\ntags:\n  - ai\n  - rag\n---\n\n# 본문\n내용입니다.';
    const parsed = parseFrontmatter(raw);
    expect(parsed.hasFrontmatter).toBe(true);
    expect(parsed.data.title).toBe('테스트 노트');
    expect(parsed.data.tags).toEqual(['ai', 'rag']);
    expect(parsed.body).toContain('# 본문');

    const serialized = serializeFrontmatter({ ...parsed.data, updated: '2026-12-23' }, parsed.body);
    const reparsed = parseFrontmatter(serialized);
    expect(reparsed.data.updated).toBe('2026-12-23');
    expect(reparsed.data.title).toBe('테스트 노트');
    expect(reparsed.body.trim()).toBe('# 본문\n내용입니다.');
  });

  it('parses wikilinks with alias, heading, and embed flag', () => {
    expect(parseWikilinkInner('Alpha Note|알파 별칭')).toEqual({
      target: 'Alpha Note',
      heading: '',
      alias: '알파 별칭',
      raw: 'Alpha Note|알파 별칭',
      embed: false,
    });
    expect(parseWikilinkInner('Beta#세부 절|섹션')).toEqual({
      target: 'Beta',
      heading: '세부 절',
      alias: '섹션',
      raw: 'Beta#세부 절|섹션',
      embed: false,
    });
  });

  it('converts wikilinks for reading view while ignoring code blocks', () => {
    const input = '보기: [[Alpha|알파]] 그리고 `[[IgnoreMe]]`\n\n```md\n[[AlsoIgnore]]\n```';
    const out = replaceWikilinksForDisplay(input);
    expect(out).toContain('[알파](wikilink:Alpha)');
    expect(out).toContain('`[[IgnoreMe]]`');
    expect(out).toContain('[[AlsoIgnore]]');
  });

  it('handles nested single brackets inside wikilink targets', () => {
    const input = '- [[[1-2 국어 중간] 시험지 원문]]\n- [[Note [v2]]]와 [[Alpha]] 및 [[Beta]]';
    const out = replaceWikilinksForDisplay(input);
    expect(out).toContain(
      `[[1-2 국어 중간] 시험지 원문](wikilink:${encodeURIComponent('[1-2 국어 중간] 시험지 원문')})`
    );
    expect(out).toContain(`[Note [v2]](wikilink:${encodeURIComponent('Note [v2]')})`);
    expect(out).toContain('[Alpha](wikilink:Alpha)');
    expect(out).toContain('[Beta](wikilink:Beta)');
  });

  it('resolves vault files and scores fuzzy matches', () => {
    const files: VaultFileNode[] = [
      {
        type: 'file',
        kind: 'markdown',
        ext: '.md',
        name: '[RAG] 하이브리드 검색.md',
        stem: '[RAG] 하이브리드 검색',
        path: '프로젝트/[RAG] 하이브리드 검색.md',
        category: '프로젝트',
        size: 100,
        mtime: 1,
        mtime_str: '',
        is_meta: false,
      },
    ];
    expect(resolveVaultFile('[RAG] 하이브리드 검색', files)?.path).toBe('프로젝트/[RAG] 하이브리드 검색.md');
    expect(resolveVaultFile('프로젝트/[RAG] 하이브리드 검색.md', files)?.stem).toBe('[RAG] 하이브리드 검색');
    expect(fuzzyScore('rag하', '[RAG] 하이브리드 검색')).toBeGreaterThan(0);
    expect(fuzzyScore('zzzz', '[RAG] 하이브리드 검색')).toBe(0);
  });
});
