import { highlightSegments } from './editorHighlights.js'

// Find a complete path through the dictionary matches. Prefer fewer words,
// use Chinese word boundaries to break ties and leave unknown characters
// visible. Array.from keeps supplementary Han characters intact.
function splitRun(run, matches, segmenter, maxLength) {
  const chars = Array.from(run)
  const boundaries = new Set()
  if (segmenter) {
    for (const { index } of segmenter.segment(run)) boundaries.add(index)
  }
  const cost = [0]
  const previous = []
  let offset = 0
  for (let end = 1; end <= chars.length; end++) {
    offset += chars[end - 1].length
    const penalty = segmenter && end < chars.length && !boundaries.has(offset) ? 0.4 : 0
    cost[end] = Infinity
    let word = ''
    for (let start = end - 1; start >= Math.max(0, end - maxLength); start--) {
      word = chars[start] + word
      if (!matches[word] && start !== end - 1) continue
      const score = cost[start] + (matches[word] ? 1 : 10) + penalty
      if (score < cost[end]) {
        cost[end] = score
        previous[end] = start
      }
    }
  }
  const words = []
  for (let end = chars.length; end > 0; end = previous[end]) {
    words.push(chars.slice(previous[end], end).join(''))
  }
  return words.reverse()
}

export function lineWords(text, matches, matcher) {
  const segmenter = typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter('zh', { granularity: 'word' }) : null
  const maxLength = Object.keys(matches).reduce((n, word) => Math.max(n, word.length), 1)
  const tokens = []
  const entries = new Map()
  function add(word, entity) {
    if (!entries.has(word)) {
      entries.set(word, { word, entity, readings: Object.hasOwn(matches, word) ? matches[word] : [], count: 0 })
    }
    entries.get(word).count++
    tokens.push({ text: word, word })
  }
  for (const part of highlightSegments(text, matcher)) {
    if (part.entity) {
      add(part.text, part.entity)
      continue
    }
    for (const run of part.text.split(/(\p{Script=Han}+)/u)) {
      if (!run) continue
      if (!/\p{Script=Han}/u.test(run)) tokens.push({ text: run })
      else for (const word of splitRun(run, matches, segmenter, maxLength)) add(word)
    }
  }
  return { tokens, entries: [...entries.values()] }
}
