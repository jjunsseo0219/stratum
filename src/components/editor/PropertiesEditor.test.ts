// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it, vi } from 'vitest';
import { PropertiesEditor } from './PropertiesEditor';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('PropertiesEditor tags comma editing', () => {
  it('preserves trailing comma while typing and commits parsed tags on Enter', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);
    const onChange = vi.fn();

    act(() => {
      root.render(
        React.createElement(PropertiesEditor, {
          frontmatter: { title: 'Test', tags: ['기획'] },
          schemaIssues: [],
          onChange,
        })
      );
    });

    const inputs = Array.from(container.querySelectorAll('input.props-val-input')) as HTMLInputElement[];
    const tagsInput = inputs[1];
    expect(tagsInput.value).toBe('기획');

    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;

    act(() => {
      tagsInput.focus();
      setter.call(tagsInput, '기획, ');
      tagsInput.dispatchEvent(new Event('input', { bubbles: true }));
    });

    // Trailing comma must NOT be stripped while typing
    expect(tagsInput.value).toBe('기획, ');
    expect(onChange).not.toHaveBeenCalled();

    act(() => {
      setter.call(tagsInput, '기획, 회의, 테스트');
      tagsInput.dispatchEvent(new Event('input', { bubbles: true }));
    });
    expect(tagsInput.value).toBe('기획, 회의, 테스트');

    act(() => {
      tagsInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });

    expect(onChange).toHaveBeenCalledWith({
      title: 'Test',
      tags: ['기획', '회의', '테스트'],
    });

    act(() => {
      root.unmount();
    });
    container.remove();
  });
});
