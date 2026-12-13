import { expect, it } from 'vitest'
import { buildMatcher } from './editorHighlights'
import { lineWords } from './lineDictionary'

it('preserves names, punctuation, unknown characters and repeated words in order', () => {
  const text = '林舟进图书馆，林舟𠀀。 2026!'
  const matcher = buildMatcher([{ untranslated: '林舟', translation: 'Lin Zhou' }], 'untranslated')
  const matches = { 林: [{}], 舟: [{}], 进: [{}], 图书: [{}], 图书馆: [{}] }
  const { tokens, entries } = lineWords(text, matches, matcher)
  expect(tokens.map(t => t.text).join('')).toBe(text)
  expect(entries.map(e => e.word)).toEqual(['林舟', '进', '图书馆', '𠀀'])
  expect(entries[0].count).toBe(2)
  expect(entries[0].entity.translation).toBe('Lin Zhou')
  expect(entries[3].readings).toEqual([])
})

it('avoids a greedy prefix that would leave the final character unmatched', () => {
  const matches = { 研究生: [{}], 研究: [{}], 生命: [{}] }
  const { entries } = lineWords('研究生命', matches, buildMatcher([], 'untranslated'))
  expect(entries.map(e => e.word)).toEqual(['研究', '生命'])
})
