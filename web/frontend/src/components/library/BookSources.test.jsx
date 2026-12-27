// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest'
import { useState } from 'react'
import { render, fireEvent, cleanup } from '@testing-library/react'
import { SourceToggle, SourcesPanel, hasSources, languageName } from './BookSources'
import { LIBRARY_THEME } from './theme'

afterEach(cleanup)

const t = LIBRARY_THEME.light

function Harness({ book }) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <SourceToggle book={book} open={open} onToggle={() => setOpen(o => !o)} t={t} />
      {open && hasSources(book) && <SourcesPanel book={book} t={t} />}
    </div>
  )
}

const BOOK = {
  source_language: 'zh',
  original_url: 'https://www.qidian.com/book/1/',
  original_site: 'qidian.com',
  sources: [
    { url: 'https://twkan.com/book/1.html', site: 'twkan.com' },
    { url: 'https://69shuba.com/book/2/', site: '69shuba.com' },
  ],
}

describe('BookSources', () => {
  it('names the language', () => {
    expect(languageName('zh')).toBe('Chinese')
    expect(languageName('')).toBe('')
  })

  it('opens a panel with the original and the source links', () => {
    const { getByRole, queryByText, getByText } = render(<Harness book={BOOK} />)
    const toggle = getByRole('button', { name: /Source: Chinese/ })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(queryByText('qidian.com')).toBeNull()

    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    const original = getByText('qidian.com').closest('a')
    expect(original.getAttribute('href')).toBe(BOOK.original_url)
    expect(original.getAttribute('rel')).toContain('nofollow')
    expect(original.getAttribute('target')).toBe('_blank')
    expect(getByText('twkan.com').closest('a').getAttribute('href')).toBe(BOOK.sources[0].url)
    expect(getByText('69shuba.com')).toBeTruthy()

    fireEvent.click(toggle)
    expect(queryByText('qidian.com')).toBeNull()
  })

  it('leaves out the Original row when there is none', () => {
    const book = { ...BOOK, original_url: null, original_site: null }
    const { getByRole, queryByText, getByText } = render(<Harness book={book} />)
    fireEvent.click(getByRole('button'))
    expect(queryByText('Original')).toBeNull()
    expect(getByText('twkan.com')).toBeTruthy()
  })

  it('is plain text when the book lists no sources', () => {
    const { queryByRole, getByText } = render(<Harness book={{ source_language: 'ko', sources: [] }} />)
    expect(queryByRole('button')).toBeNull()
    expect(getByText('Source: Korean')).toBeTruthy()
  })
})
