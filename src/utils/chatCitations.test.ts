import { describe, expect, it } from 'vitest';
import { extractAtMentionQuery, parseInlineCitations } from './chatCitations';

describe('chatCitations helpers', () => {
  it('tokenizes numeric inline citations and ignores non-numeric brackets', () => {
    const tokens = parseInlineCitations('핵심 [1] 내용과 [비인용] 그리고 [2][10] 참고.');
    expect(tokens).toEqual([
      { type: 'text', value: '핵심 ' },
      { type: 'citation', index: 1 },
      { type: 'text', value: ' 내용과 [비인용] 그리고 ' },
      { type: 'citation', index: 2 },
      { type: 'citation', index: 10 },
      { type: 'text', value: ' 참고.' },
    ]);
  });

  it('returns plain text when there are no citations', () => {
    expect(parseInlineCitations('인용 없는 문장')).toEqual([
      { type: 'text', value: '인용 없는 문장' },
    ]);
    expect(parseInlineCitations('')).toEqual([]);
  });

  it('detects active @mention query immediately before cursor', () => {
    expect(extractAtMentionQuery('안녕 @알파', 6)).toEqual({ query: '알파', start: 3, end: 6 });
    expect(extractAtMentionQuery('@', 1)).toEqual({ query: '', start: 0, end: 1 });
    expect(extractAtMentionQuery('email@example.com', 17)).toBeNull();
    expect(extractAtMentionQuery('@알파 다음 단어', 9)).toBeNull();
  });
});
