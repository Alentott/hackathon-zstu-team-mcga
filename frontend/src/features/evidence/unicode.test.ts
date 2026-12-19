import { expect, it } from 'vitest'
import { collapseRuns, codePointLength, cpToU16, locateByOffsets, spanToUtf16 } from './unicode'
import { planHighlights } from './highlight'

// Backend offsets are Python code points; JS strings index UTF-16 units.
// These fixtures must never appear in production code, only in tests.

it('converts offsets across astral characters', () => {
  const text = 'a😀队列b'
  expect(codePointLength(text)).toBe(5)
  expect(spanToUtf16(text, 1, 2)).toEqual([1, 3])   // the emoji itself
  expect(spanToUtf16(text, 2, 4)).toEqual([3, 5])   // 队列
  expect(cpToU16(text, 0)).toBe(0)
  expect(cpToU16(text, 999)).toBe(text.length)      // clamp, never NaN
})

it('verifies quotes only on an exact code point slice', () => {
  const text = '双向队列 提供在两端插入和删除' // 提=5 供=6 (code points)
  expect(locateByOffsets(text, '提供', 5, 7)?.from).toBe(5)
  // mismatch => null so the caller keeps quote/page/source and skips highlight
  expect(locateByOffsets(text, '供提', 5, 7)).toBeNull()
})

it('handles math symbols and combined emoji in offset conversion', () => {
  const text = '若n%capacity==0👍🏻则'
  expect(locateByOffsets(text, '则', 16, 17)?.from).toBe(text.indexOf('则'))
  expect(locateByOffsets(text, '👍🏻', 14, 15)).toBeNull() // 1 code point ≠ the emoji sequence length assumption
})

it('finds a quote spanning multiple text pieces with whitespace', () => {
  const pieces = [{ str: '栈遵循' }, { str: '后进\n' }, { str: '先出的规则。' }]
  const ranges = planHighlights(pieces, '后进先出')
  expect(ranges).not.toBeNull()
  expect(ranges!.map(r => r.index)).toEqual([1, 2])
  // trailing newline stays inside piece 1's range because it is not part of the
  // flattened match; the raw slice covers the matched characters
  expect(pieces[1].str.slice(ranges![0].from).trim()).toBe('后进')
  expect(pieces[2].str.slice(ranges![1].from, ranges![1].to)).toBe('先出')
})

it('matches astral text in the PDF layer via UTF-16 ranges', () => {
  const pieces = [{ str: '例：🍌代表进' }, { str: '队操作' }]
  const ranges = planHighlights(pieces, '🍌代表进队')
  expect(ranges).not.toBeNull()
  expect(pieces[0].str.slice(ranges![0].from, ranges![0].to)).toBe('🍌代表进')
})

it('returns null instead of a wrong highlight', () => {
  expect(planHighlights([{ str: '普通队列先进先出' }], '双向队列')).toBeNull()
  expect(planHighlights([], '任意')).toBeNull()
  expect(planHighlights([{ str: 'ok' }], '   ')).toBeNull()
})

it('collapseRuns strips every whitespace kind', () => {
  expect(collapseRuns(' 提\n供\t 端 ')).toBe('提供端')
})

it('rejects repeated, whitespace equivalent and overlapping matches', () => {
  expect(planHighlights([{ str: '先入先出' }, { str: '先 入先出' }], '先入先出')).toBeNull()
  expect(planHighlights([{ str: '🍌🍌🍌' }], '🍌🍌')).toBeNull()
})
