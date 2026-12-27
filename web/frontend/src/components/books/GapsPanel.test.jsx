import { describe, expect, it } from 'vitest'
import { findingSummary } from './GapsPanel'

describe('findingSummary', () => {
  it('names the chapter a duplicate copies', () => {
    const f = { kind: 'duplicate', chapter_number: 1160, detail: { of: 1159, similarity: 1, where: 'saved' } }
    expect(findingSummary(f)).toBe('ch 1160 holds ch 1159’s text (100% alike) (translated)')
  })

  it('describes a queued placeholder', () => {
    const f = { kind: 'tiny', chapter_number: 12, detail: { chars: 18, verdict: 'suspect', where: 'queued' } }
    expect(findingSummary(f)).toBe('ch 12: 18 chars, author’s note? (queued)')
  })
})

describe('source problems', () => {
  it('labels a chapter the translator flagged', async () => {
    const { findingSummary, KIND_LABEL } = await import('./GapsPanel')
    const f = { kind: 'source_mismatch', chapter_number: 1257, detail: { flag: '[Source text …]' } }
    expect(KIND_LABEL[f.kind]).toBe('Wrong text?')
    expect(findingSummary(f)).toBe('ch 1257: the translator says the source text is wrong')
  })

  it('names every chapter sharing one text', async () => {
    const { findingSummary } = await import('./GapsPanel')
    const f = { kind: 'duplicate', chapter_number: 573, detail: { of: 574, shared_by: [574, 597, 610] } }
    expect(findingSummary(f)).toMatch(/ch 573 shares one text with ch 574, 597, 610/)
  })
})

describe('duplicateTriage', () => {
  it('explains a chapter posted twice', async () => {
    const { duplicateTriage } = await import('./GapsPanel')
    const f = { kind: 'duplicate', chapter_number: 337, detail: { of: 336, resolution: 'remove', triage: {
      by: 'titles_same', action: 'remove', title: '第337章 懸念編織', checked: ['twkan.com', 'sto9.com'] } } }
    expect(duplicateTriage(f)).toMatch(/Both are “第337章 懸念編織” and no source \(twkan.com, sto9.com\)/)
    expect(duplicateTriage(f)).toMatch(/Remove the repeat/)
  })

  it('names the copy when the later chapter is confirmed', async () => {
    const { duplicateTriage, findingSummary } = await import('./GapsPanel')
    const f = { kind: 'duplicate', chapter_number: 1046, detail: { of: 1045, target: 1045, triage: {
      by: 'titles_differ', title: '第1046章 法旨', of_title: '第1045章 古神' } } }
    expect(duplicateTriage(f)).toMatch(/so ch 1045 is the copy/)
    expect(findingSummary(f)).toBe('ch 1045 and ch 1046 hold the same text — ch 1045 is the copy')
  })
})
