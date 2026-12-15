// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, fireEvent, cleanup } from '@testing-library/react'
import { useState } from 'react'
import SourceUrlsInput, { extractUrls, mergeUrls, urlKey } from './SourceUrlsInput'

afterEach(cleanup)

describe('url helpers', () => {
  it('keys URLs like the backend url_key', () => {
    expect(urlKey('http://www.twkan.com/book/9486.html/')).toBe('twkan.com/book/9486.html')
    expect(urlKey('twkan.com/book/9486.html')).toBe('twkan.com/book/9486.html')
    expect(urlKey('https://x.com/a?b=1')).toBe('x.com/a?b=1')
  })

  it('pulls every address out of pasted text', () => {
    const { urls, rest } = extractUrls(
      'https://uukanshu.cc/book/23222/\ntwkan.com/book/9486.html, see also notes')
    expect(urls).toEqual(['https://uukanshu.cc/book/23222/', 'https://twkan.com/book/9486.html'])
    expect(rest).toBe('see also notes')
  })

  it('drops trailing punctuation and ignores non-addresses', () => {
    expect(extractUrls('at https://a.com/x.').urls).toEqual(['https://a.com/x'])
    expect(extractUrls('e.g. version 1.2').urls).toEqual([])
  })

  it('merges by key, keeping the first spelling and the order', () => {
    expect(mergeUrls(['https://a.com/x'], ['http://www.a.com/x/', 'b.org/y']))
      .toEqual(['https://a.com/x', 'https://b.org/y'])
  })
})

function Harness({ initial = [], onChange }) {
  const [urls, setUrls] = useState(initial)
  const [input, setInput] = useState('')
  return (
    <SourceUrlsInput urls={urls} input={input} onInputChange={setInput}
      onChange={(u) => { setUrls(u); onChange?.(u) }} />
  )
}

describe('SourceUrlsInput', () => {
  it('turns a multi-line paste into chips, primary first', () => {
    const onChange = vi.fn()
    const { getByRole, getAllByTitle } = render(<Harness onChange={onChange} />)
    fireEvent.paste(getByRole('textbox'), {
      clipboardData: { getData: () => 'https://uukanshu.cc/book/23222/\nhttps://twkan.com/book/9486.html' },
    })
    expect(onChange).toHaveBeenLastCalledWith(
      ['https://uukanshu.cc/book/23222/', 'https://twkan.com/book/9486.html'])
    expect(getAllByTitle('Remove source')).toHaveLength(2)
  })

  it('stars an alternate into the primary slot and removes chips', () => {
    const onChange = vi.fn()
    const { getByTitle, getAllByTitle } = render(
      <Harness initial={['https://a.com/1', 'https://b.com/2']} onChange={onChange} />)
    fireEvent.click(getByTitle('Make this the primary source (scraping follows it)'))
    expect(onChange).toHaveBeenLastCalledWith(['https://b.com/2', 'https://a.com/1'])
    fireEvent.click(getAllByTitle('Remove source')[1])
    expect(onChange).toHaveBeenLastCalledWith(['https://b.com/2'])
  })

  it('adds on Enter, ignores duplicates, and flags leftover text', () => {
    const onChange = vi.fn()
    const { getByRole, getByText } = render(<Harness initial={['https://a.com/1']} onChange={onChange} />)
    const box = getByRole('textbox')
    fireEvent.change(box, { target: { value: 'http://www.a.com/1/' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(onChange).not.toHaveBeenCalled()
    fireEvent.change(box, { target: { value: 'nonsense' } })
    expect(getByText(/isn’t a web address/)).toBeTruthy()
  })
})
