/**
 * @vitest-environment jsdom
 *
 * Regression tests for Phase 4 public frontend functional fixes.
 */
import { describe, it, expect } from 'vitest'
import { renderBlock, parseFootnotes, linkifyFootnotes } from './chapterMarkdown'
import { buildTermMatcher, applyTermHighlights, clearTermHighlights } from './readerHighlights'
import { applyFilters } from './libraryFilter'

describe('Phase 4 chapterMarkdown fixes', () => {
  it('wraps rendered tables in .table-wrap and preserves pipe-table alignment', () => {
    const md = [
      '| Stat | Value | Right |',
      '| :--- | :---: | ---: |',
      '| HP | 100 | 50 |',
    ].join('\n')
    const html = renderBlock(md)
    expect(html).toContain('<div class="table-wrap"><table>')
    expect(html).toContain('</table></div>')
    expect(html).toContain('<th align="center">Value</th>')
    expect(html).toContain('<td align="right">50</td>')
  })

  it('parseFootnotes only reads trailing definition blocks, ignoring mid-chapter [1] lines', () => {
    const lines = [
      '[1] System notification: Quest started!',
      '',
      'He nodded and stepped forward[2].',
      '',
      '[2] Actual trailing footnote.',
    ]
    const { map, ids } = parseFootnotes(lines)
    expect(map).toEqual({ 2: 'Actual trailing footnote.' })
    expect(ids).toEqual(new Set(['2']))
  })

  it('linkifyFootnotes does not emit nested <a> tags inside existing links', () => {
    const html = '<p><a href="https://example.com">Link⟦FN:1⟧</a> and body⟦FN:2⟧</p>'
    const out = linkifyFootnotes(html)
    expect(out).toContain('<a href="https://example.com">Link<span class="footnote-ref" data-fn="1" role="button" tabindex="0">[1]</span></a>')
    expect(out).toContain('and body<a class="footnote-ref" data-fn="2" role="button" tabindex="0">[2]</a>')
  })
})

describe('Phase 4 readerHighlights fixes', () => {
  it('respects Unicode word boundaries for accented Latin names while still matching CJK', () => {
    const terms = [
      { id: 1, category: 'characters', translation: 'Éclair', untranslated: '闪光', note: 'Lightning mage.' },
    ]
    const root = document.createElement('div')
    root.innerHTML = '<p>Éclair cast a spell, not Éclairage. 闪光出现了。</p>'
    applyTermHighlights(root, buildTermMatcher(terms, { genderedCategories: ['characters'] }))
    const spans = [...root.querySelectorAll('span.term-note')]
    expect(spans.map(s => s.textContent)).toEqual(['Éclair', '闪光'])
    expect(spans[0].tabIndex).toBe(0)
    expect(spans[0].getAttribute('role')).toBe('button')
    clearTermHighlights(root)
    expect(root.querySelectorAll('span.term-note')).toHaveLength(0)
    expect(root.querySelector('p').childNodes).toHaveLength(1)
  })
})

describe('Phase 4 libraryFilter Editor\'s Choice normalization', () => {
  it('matches apostrophe/spelling variants when filtering by editor\'s choice', () => {
    const list = [
      { id: 1, title: 'Curly', tags: ['Editor’s Choice'] },
      { id: 2, title: 'NoApos', tags: ['Editors Choice'] },
      { id: 3, title: 'Plain', tags: ['xianxia'] },
    ]
    const out = applyFilters(list, { tags: ["editor's choice"] })
    expect(out.map(b => b.id)).toEqual([1, 2])
  })
})
