/**
 * letterMd (GW3 Phase 1, Group F) — the shared editor's-letter markdown
 * renderer. Focus: `toBlocks` per-line handling (the bug: a `\s+ → space`
 * collapse folded a heading's following prose INTO the heading).
 */
import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import { toBlocks, inline, renderLetterBlocks } from './letterMd';

describe('letterMd.toBlocks', () => {
  it('a heading + prose in ONE block becomes a heading AND a paragraph', () => {
    const blocks = toBlocks('## The overall read\nYou have bones here.');
    expect(blocks).toEqual([
      { kind: 'heading', level: 'h5', text: 'The overall read' },
      { kind: 'para', text: 'You have bones here.' },
    ]);
  });

  it('a bare heading block stays a lone heading', () => {
    expect(toBlocks('# Title')).toEqual([{ kind: 'heading', level: 'h4', text: 'Title' }]);
  });

  it('a multi-line paragraph with no heading collapses to one paragraph', () => {
    expect(toBlocks('Line one\nline two')).toEqual([{ kind: 'para', text: 'Line one line two' }]);
  });

  it('separate blocks split on blank lines', () => {
    const blocks = toBlocks('First para.\n\n### Sub\nSecond para.');
    expect(blocks).toEqual([
      { kind: 'para', text: 'First para.' },
      { kind: 'heading', level: 'h6', text: 'Sub' },
      { kind: 'para', text: 'Second para.' },
    ]);
  });
});

describe('letterMd.inline', () => {
  it('renders **bold** and *italic* as real nodes, never raw markup', () => {
    const { container } = render(<p>{inline('You have **bones** and *nerve*.')}</p>);
    expect(container.querySelector('strong')?.textContent).toBe('bones');
    expect(container.querySelector('em')?.textContent).toBe('nerve');
    expect(container.textContent).not.toMatch(/[*]/);
  });
});

describe('letterMd.renderLetterBlocks', () => {
  it('review-qualifies each block pid so citations bind to the right review', () => {
    const { container } = render(<div>{renderLetterBlocks(toBlocks('# H\n\nprose'), 'rZZ')}</div>);
    expect(container.querySelector('[data-pid="lt-rZZ-open-0"]')).toBeTruthy();
    expect(container.querySelector('[data-pid="lt-rZZ-open-1"]')).toHaveTextContent('prose');
    for (const el of container.querySelectorAll('[data-pid]')) {
      expect(el.getAttribute('data-doc')).toBe('letter');
    }
  });
});
