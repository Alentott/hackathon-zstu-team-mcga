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
