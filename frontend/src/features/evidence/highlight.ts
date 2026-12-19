// Locate a quote inside a PDF page's text layer so it can be highlighted.
// Deliberately pure (no DOM) so behaviour is unit-testable; PdfPage maps the
// returned ranges onto absolutely positioned overlays. If nothing is found,
// the caller keeps showing the quote, page number and source — the drawer
// must never crash because highlighting failed.

export interface TextPiece {
  str: string
}

export interface PieceRange {
  index: number
  from: number
  to: number
}

/** Strip all whitespace so line-broken PDF text still matches a flowing quote. */
function flatten(text: string) {
  let out = ''
  for (const ch of text) if (!/\s/.test(ch)) out += ch
  return out
}

/**
 * Match `needle` against the concatenation of `pieces` with whitespace
 * removed. Returns per-piece UTF-16 ranges to highlight, or null when the
 * quote has no unique match on this page.
 */
export function planHighlights(pieces: readonly TextPiece[], needle: string): PieceRange[] | null {
  const match = locateQuote(pieces, needle)
  return match === 'ambiguous' ? null : match
}

export function locateQuote(pieces: readonly TextPiece[], needle: string): PieceRange[] | 'ambiguous' | null {
  const target = flatten(needle)
  if (!target) return null
  let stream = ''
  const bounds: Array<[number, number]> = [] // per piece: [startInStream, endInStream]
  for (const piece of pieces) {
    const flat = flatten(piece.str)
    bounds.push([stream.length, stream.length + flat.length])
    stream += flat
  }
  const at = stream.indexOf(target)
  if (at < 0) return null
  // Advance one code unit so overlapping occurrences also count.
  if (stream.indexOf(target, at + 1) >= 0) return 'ambiguous'
  const ranges: PieceRange[] = []
  for (let i = 0; i < pieces.length; i++) {
    const [s, e] = bounds[i]
    const from = Math.max(s, at)
    const to = Math.min(e, at + target.length)
    if (to <= from) continue
    // Map flattened offsets back into the raw piece string.
    const rawFrom = offsetInPiece(pieces[i].str, from - s)
    const rawTo = offsetInPiece(pieces[i].str, to - s)
    if (rawTo > rawFrom) ranges.push({ index: i, from: rawFrom, to: rawTo })
  }
  return ranges.length ? ranges : null
}

/** Convert an offset inside whitespace-stripped text back to the raw string. */
function offsetInPiece(raw: string, flatOffset: number) {
  if (flatOffset <= 0) return 0
  let seen = 0
  for (let i = 0; i < raw.length; i++) {
    if (!/\s/.test(raw[i])) {
      if (seen === flatOffset) return i
      seen += 1
    }
  }
  return raw.length
}
