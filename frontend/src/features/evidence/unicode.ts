// Backend spans use Python character offsets: code points, left-closed right-open.
// JavaScript strings index UTF-16 code units. Emoji and other astral characters
// take two code units in JS but one in Python, so offsets must be converted
// before slicing page text for highlighting.

/** Number of Python characters (code points) in a JS string. */
export function codePointLength(text: string) {
  let count = 0
  for (const _ of text) count += 1
  return count
}

/** Convert one Python code point offset to a UTF-16 index within `text`. */
export function cpToU16(text: string, offset: number) {
  if (offset <= 0) return 0
  let codePoints = 0
  let index = 0
  while (index < text.length && codePoints < offset) {
    const size = text.charCodeAt(index) >= 0xd800 && text.charCodeAt(index) < 0xdc00 ? 2 : 1
    index += size
    codePoints += 1
  }
  return codePoints < offset ? text.length : index
}

/** Convert a Python [start, end) span to a UTF-16 [start, end) slice range. */
export function spanToUtf16(text: string, start: number, end: number): [number, number] {
  const from = cpToU16(text, start)
  const to = cpToU16(text, Math.max(end, start))
  return [from, to]
}

/**
 * Verify a quote against page text using code point offsets, returning the
 * UTF-16 range only when the slice matches exactly. Never fuzzy-match: if the
 * stored span does not reproduce the quote, highlighting is abandoned and the
 * caller still shows quote, page and source.
 */
export function locateByOffsets(text: string, quote: string, start: number, end: number) {
  const [from, to] = spanToUtf16(text, start, end)
  return text.slice(from, to) === quote ? { from, to } : null
}

/** Normalise whitespace for text-layer search; keeps offsets on the original. */
export function collapseRuns(text: string) {
  return text.replace(/\s+/g, '')
}
