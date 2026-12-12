import { it, expect } from 'vitest'
import { findParagraph, readBackup, resolveChapter } from './readerAnchors'

it('follows chapter identity after renumbering and handles legacy progress', () => {
  const chapters = [
    { id: 23, chapter: 1 },
    { id: 17, chapter: 2 },
  ]
  expect(resolveChapter({ chapterId: 17, chapter: 1 }, chapters)).toBe(2)
  expect(resolveChapter(1, chapters)).toBe(1)
  expect(resolveChapter({ chapterId: 26, chapter: 1 }, chapters)).toBeUndefined()
})
it('finds a nearby paragraph even after formatting and small edits', () => {
  const text = 'A little way down the hillside, the two old trees stood in the wind.'
  const nodes = [text, 'Other', text.replace('trees', 'ash trees')].map((textContent) => ({ textContent }))
  expect(findParagraph(nodes, { text: text.toUpperCase(), index: 2 })).toBe(nodes[0])
  nodes.shift()
  expect(findParagraph(nodes, { text, index: 1 })).toBe(nodes[1])
  expect(findParagraph(nodes, { text: 'unrelated', index: 0 })).toBe(null)
})
it('round trips anonymous progress and rejects bogus backups', () => {
  const mark = { chapterId: 12, chapter: 3, scrollRatio: 0.4, anchor: { index: 7, text: '紫', offset: 0 } }
  const file = { version: 1, progress: { 5: mark }, bookmarks: { 5: [mark] } }
  expect(readBackup(JSON.stringify(file)).bookmarks[5]).toEqual([mark])
  for (const progress of [{ bad: mark }, { 5: { ...mark, scrollRatio: 2 } }, { 1: { chapter: '3' } }]) {
    expect(() => readBackup(JSON.stringify({ ...file, progress }))).toThrow()
  }
})
