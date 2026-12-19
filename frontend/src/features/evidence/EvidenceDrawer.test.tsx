// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import EvidenceDrawer from './EvidenceDrawer'

const mocks = vi.hoisted(() => ({
  api: vi.fn(), getDocument: vi.fn(), destroy: vi.fn(), page: vi.fn(), cancel: vi.fn(),
}))
vi.mock('../../api/client', () => ({ api: mocks.api }))
vi.mock('pdfjs-dist', () => ({ getDocument: mocks.getDocument, GlobalWorkerOptions: {} }))

const quote = {
  id: 'e1', source_id: 's1', name: '教材.pdf', role: 'textbook', version: 1, ordinal: 3,
  pdf_page: 3, printed_label: '1', start: 0, end: 8, quote: '栈遵循后进先出。',
}

// Code-point offsets vs UTF-16: the quote slice must be found via converted
// offsets, and a page whose text layer lacks the fragment must degrade.
const textLayer = (items: Array<{ str: string; transform: number[]; width: number; height: number }>) => ({
  getTextContent: async () => ({ items }),
})

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('renders the exact PDF ordinal using local resources and cancels pending renders', async () => {
  mocks.api.mockResolvedValueOnce(quote).mockResolvedValueOnce({ arrayBuffer: async () => new ArrayBuffer(4) })
  mocks.destroy.mockResolvedValue(undefined)
  mocks.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 4, getPage: mocks.page }), destroy: mocks.destroy,
  })
  mocks.page.mockResolvedValue({
    getViewport: () => ({ width: 800, height: 1200 }),
    render: () => ({ promise: new Promise(() => {}), cancel: mocks.cancel }),
  })
  const view = render(<EvidenceDrawer cid="c" id="e1" onClose={vi.fn()} />)
  expect(await screen.findByText('教材 · PDF 3 / 印刷 1')).toBeTruthy()
  await waitFor(() => expect(mocks.page).toHaveBeenCalledWith(3))
  expect(mocks.api.mock.calls.map(call => call[0])).toEqual(['/courses/c/evidence/e1', '/courses/c/sources/s1/file'])
  const options = mocks.getDocument.mock.calls[0][0]
  for (const prop of ['cMapUrl', 'standardFontDataUrl', 'wasmUrl', 'iccUrl']) {
    expect(new URL(options[prop]).origin).toBe(location.origin)
  }
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  await waitFor(() => expect(mocks.page).toHaveBeenCalledWith(4))
  expect(mocks.cancel).toHaveBeenCalledTimes(1)
  view.unmount()
  expect(mocks.destroy).toHaveBeenCalledOnce()
})

it('keeps the quote on PDF failure and offers a retry', async () => {
  mocks.api.mockResolvedValueOnce(quote).mockRejectedValueOnce(new Error('offline'))
  render(<EvidenceDrawer cid="c" id="e1" onClose={vi.fn()} />)
  expect(await screen.findByRole('button', { name: '重试原页' })).toBeTruthy()
  expect(screen.getByText(quote.quote)).toBeTruthy()
})

it('never requests a PDF for pasted text, closes with Escape and restores focus', async () => {
  mocks.api.mockResolvedValueOnce({ ...quote, role: 'exercise', pdf_page: null, printed_label: null })
  const close = vi.fn()
  const trigger = document.createElement('button')
  document.body.append(trigger)
  trigger.focus()
  const view = render(<EvidenceDrawer cid="c" id="e1" onClose={close} />)
  expect(await screen.findByText('作业 · 文本片段 3')).toBeTruthy()
  expect(mocks.api).toHaveBeenCalledOnce()
  expect(screen.queryByText(/PDF 原页$/)).toBeNull()
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(close).toHaveBeenCalledOnce()
  view.unmount()
  expect(document.activeElement).toBe(trigger)
  trigger.remove()
})

it('highlights the quote on the PDF page using the text layer', async () => {
  mocks.api.mockResolvedValueOnce(quote).mockResolvedValueOnce({ arrayBuffer: async () => new ArrayBuffer(4) })
  mocks.destroy.mockResolvedValue(undefined)
  mocks.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 4, getPage: mocks.page }), destroy: mocks.destroy,
  })
  mocks.page.mockResolvedValue({
    ...textLayer([
      { str: '5.1 ', transform: [12, 0, 0, 12, 60, 720], width: 24, height: 12 },
      { str: '栈遵循后进', transform: [12, 0, 0, 12, 90, 720], width: 60, height: 12 },
      { str: '先出。', transform: [12, 0, 0, 12, 60, 690], width: 36, height: 12 },
    ]),
    getViewport: () => viewport,
    render: () => ({ promise: Promise.resolve(), cancel: mocks.cancel }),
    cleanup: () => undefined,
  })
  render(<EvidenceDrawer cid="c" id="e1" onClose={vi.fn()} />)
  await waitFor(() => expect(document.querySelector('.ev-highlights span')).toBeTruthy())
  const boxes = document.querySelectorAll<HTMLElement>('.ev-highlights span')
  expect(Array.from(boxes, box => [box.style.left, box.style.width])).toEqual([['15%', '10%'], ['10%', '6%']])
  expect(parseFloat(boxes[1].style.top)).toBeGreaterThan(parseFloat(boxes[0].style.top))
  expect(screen.queryByText(/未能在原页中定位/)).toBeNull()
})

it('degrades gracefully when highlighting fails: quote, page and source stay', async () => {
  mocks.api.mockResolvedValueOnce(quote).mockResolvedValueOnce({ arrayBuffer: async () => new ArrayBuffer(4) })
  mocks.destroy.mockResolvedValue(undefined)
  mocks.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 4, getPage: mocks.page }), destroy: mocks.destroy,
  })
  mocks.page.mockResolvedValue({
    ...textLayer([{ str: '完全无关的一页扫描内容', transform: [12, 0, 0, 12, 60, 700], width: 200, height: 12 }]),
    getViewport: () => viewport,
    render: () => ({ promise: Promise.resolve(), cancel: mocks.cancel }),
    cleanup: () => undefined,
  })
  render(<EvidenceDrawer cid="c" id="e1" onClose={vi.fn()} />)
  expect(await screen.findByText(/未能在原页中定位/)).toBeTruthy()
  expect(screen.getByText(quote.quote)).toBeTruthy()
  expect(screen.getByText('教材 · PDF 3 / 印刷 1')).toBeTruthy()
  expect(screen.getByRole('dialog')).toBeTruthy() // the drawer never crashes
})

it('survives a broken text layer (getTextContent throws) without losing the page', async () => {
  mocks.api.mockResolvedValueOnce(quote).mockResolvedValueOnce({ arrayBuffer: async () => new ArrayBuffer(4) })
  mocks.destroy.mockResolvedValue(undefined)
  mocks.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 4, getPage: mocks.page }), destroy: mocks.destroy,
  })
  mocks.page.mockResolvedValue({
    getTextContent: async () => { throw new Error('no text layer') },
    getViewport: () => viewport,
    render: () => ({ promise: Promise.resolve(), cancel: mocks.cancel }),
    cleanup: () => undefined,
  })
  render(<EvidenceDrawer cid="c" id="e1" onClose={vi.fn()} />)
  expect(await screen.findByText(/引用文本、页码与来源均已保留/)).toBeTruthy()
  expect(screen.getByText(quote.quote)).toBeTruthy()
})

const viewport = {
  width: 600, height: 800, rotation: 0,
  convertToViewportPoint: (x: number, y: number) => [x, 800 - y],
}

it.each([
  ['先入先出', ['先入先出', '先入先出'], true, 0],
  ['先入先出', ['先 入先出', '先入', '先出'], true, 0],
  ['哈哈', ['哈哈哈'], true, 0],
  ['先入先出', ['例子：先入先出，适用于队列'], false, 0],
  ['🍌进队', ['🍌进', '队操作'], false, 0],
  ['栈', [], false, 0],
  ['栈', ['栈'], false, 90],
] as const)('keeps the page without misleading boxes for %s in %j', async (needle, strings, ambiguous, rotation) => {
  mocks.api.mockResolvedValueOnce({ ...quote, quote: needle }).mockResolvedValueOnce({ arrayBuffer: async () => new ArrayBuffer(4) })
  mocks.destroy.mockResolvedValue(undefined)
  mocks.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 4, getPage: mocks.page }), destroy: mocks.destroy,
  })
  mocks.page.mockResolvedValue({
    ...textLayer(strings.map(str => ({ str, transform: [12, 0, 0, 12, 60, 700], width: 120, height: 12 }))),
    getViewport: () => ({ ...viewport, rotation }),
    render: () => ({ promise: Promise.resolve(), cancel: mocks.cancel }),
    cleanup: vi.fn(),
  })
  render(<EvidenceDrawer cid="c" id="e1" onClose={vi.fn()} />)
  expect(await screen.findByText(ambiguous ? /本页有多处相同文字，暂未标出具体位置/ : /未能在原页中定位/)).toBeTruthy()
  expect(screen.getByText(needle)).toBeTruthy()
  expect(screen.getByLabelText('PDF 第 3 页').hidden).toBe(false)
  expect(document.querySelector('.ev-highlights span')).toBeNull()
})
