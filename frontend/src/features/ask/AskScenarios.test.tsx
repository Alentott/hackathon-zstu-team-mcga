// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { components } from '../../api/schema'
import { evidenceGroups } from '../evidence/EvidenceCard'
import Ask, { AnswerPanel, describeResult } from './Ask'

type Evidence = components['schemas']['Evidence']
type Answer = components['schemas']['AskResult']

// Test fixtures only — the production path never ships demo answers.
const stack = (over: Partial<Evidence> = {}): Evidence => ({
  id: 'ev-stack', source_id: 's1', name: 'Hello算法-第5章.pdf', role: 'textbook', version: 3,
  ordinal: 2, pdf_page: 2, printed_label: '85', start: 0, end: 12,
  quote: '栈遵循后进先出（LIFO）的规则。', ...over,
})
const queue = (over: Partial<Evidence> = {}): Evidence => ({
  id: 'ev-queue', source_id: 's1', name: 'Hello算法-第5章.pdf', role: 'textbook', version: 3,
  ordinal: 7, pdf_page: 7, printed_label: '90', start: 40, end: 55,
  quote: '普通队列遵循先进先出（FIFO）的规则。', ...over,
})
const base = (over: Partial<Answer> = {}): Answer => ({
  status: 'quoted', request_id: 'r1', cache: 'bypass', route_reason: 'textbook', notice: '',
  claims: [], evidence: [], usage: { calls: 0, input_total: 0, cached_input: 0, output_total: 0, usage_state: 'known' },
  ...over,
})

afterEach(cleanup)

it('1 · renders a single textbook evidence with all served fields', () => {
  render(<AnswerPanel data={base({ evidence: [stack()] })} view={vi.fn()} />)
  expect(screen.getByText('教材 · PDF 2 / 印刷 85')).toBeTruthy()
  expect(screen.getByText('Hello算法-第5章.pdf · 版本 v3')).toBeTruthy()
  expect(screen.getByText(stack().quote)).toBeTruthy()
  expect(screen.getByRole('button', { name: '查看原页 PDF 2' })).toBeTruthy()
  expect(screen.getByRole('status').textContent).toContain('仅本地查证')
})

it('2 · shows two evidence from different pages, numbered in served order', () => {
  render(<AnswerPanel data={base({ evidence: [stack(), queue()] })} view={vi.fn()} />)
  expect(screen.getByRole('button', { name: /^1教材 · PDF 2 \/ 印刷 85/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: /^2教材 · PDF 7 \/ 印刷 90/ })).toBeTruthy()
  expect(screen.getAllByRole('article')).toHaveLength(2)
})

it('3 · groups same-page cross-line fragments but keeps separate ids and quotes', () => {
  const a = stack({ id: 'dq1', ordinal: 12, pdf_page: 12, quote: '双向队列在两端' })
  const b = stack({ id: 'dq2', ordinal: 12, pdf_page: 12, quote: '提供插入和删除' })
  const view = vi.fn()
  render(<AnswerPanel data={base({ evidence: [a, b] })} view={view} />)
  expect(screen.getByText('同页引用 · 每段均为独立原文')).toBeTruthy()
  expect(screen.queryByText(a.quote + b.quote)).toBeNull() // never fabricate one joined quote
  fireEvent.click(screen.getByRole('button', { name: /^1教材 · PDF 12/ }))
  fireEvent.click(screen.getByRole('button', { name: /^2教材 · PDF 12/ }))
  expect(view.mock.calls.map(call => call[0])).toEqual(['dq1', 'dq2'])
})

it('4 · hides the printed page when null and never guesses one', () => {
  render(<AnswerPanel data={base({ evidence: [stack({ printed_label: null })] })} view={vi.fn()} />)
  expect(screen.getByRole('button', { name: /^1教材 · PDF 2$/ })).toBeTruthy()
  const pasted = stack({ role: 'exercise', pdf_page: null, printed_label: null, name: '粘贴作业.txt' })
  cleanup()
  render(<AnswerPanel data={base({ evidence: [pasted] })} view={vi.fn()} />)
  expect(screen.getByRole('button', { name: /^1作业 · 文本片段 2$/ })).toBeTruthy()
  expect(screen.getByText('粘贴作业.txt · 版本 v3 · 无 PDF 页')).toBeTruthy()
  expect(screen.getByRole('button', { name: '仅文本片段' }).hasAttribute('disabled')).toBe(true)
})

it('5 · comparison keeps both sides with their own pages and no invented subjects', () => {
  const view = vi.fn()
  render(<AnswerPanel data={base({ status: 'quoted', evidence: [stack(), queue()], route_reason: 'compare' })} view={view} />)
  const cards = screen.getAllByRole('article')
  expect(cards).toHaveLength(2)
  expect(cards[0].textContent).toContain('PDF 2')
  expect(cards[1].textContent).toContain('PDF 7')
  // The UI must not label these as "栈："/"队列：" from array order alone.
  expect(screen.queryByText(/^栈：/)).toBeNull()
  expect(screen.queryByText(/队列：/)).toBeNull()
})

it('6 · insufficient evidence states the gap and still lists any served quotes', () => {
  const data = base({ status: 'insufficient', route_reason: 'insufficient', notice: '资料中未找到完整定义。', evidence: [stack()] })
  render(<AnswerPanel data={data} view={vi.fn()} />)
  expect(screen.getByRole('heading').textContent).toBe('证据不足')
  expect(screen.getByRole('status').textContent).toContain('现有资料不足')
  expect(screen.getByText(stack().quote)).toBeTruthy() // keep the trustworthy text we do have
})

it('7 · conflict shows both contradicting quotes side by side', () => {
  render(<AnswerPanel data={base({
    status: 'conflict', route_reason: 'conflict',
    evidence: [stack({ id: 'x', quote: '期末考试占60%。' }), queue({ id: 'y', quote: '期末考试占50%。' })],
  })} view={vi.fn()} />)
  expect(screen.getByRole('status').textContent).toContain('冲突')
  expect(screen.getByText('期末考试占60%。')).toBeTruthy()
  expect(screen.getByText('期末考试占50%。')).toBeTruthy()
})

it('8 · an online timeout keeps local evidence visible', () => {
  const data = base({
    status: 'unavailable', route_reason: 'timeout',
    notice: '在线复杂讲解超时，未进入复核。未自动重试，仅展示教材原文。',
    evidence: [stack()], usage: { calls: 1, input_total: 800, cached_input: 0, output_total: null, usage_state: 'unknown' },
  })
  render(<AnswerPanel data={data} view={vi.fn()} />)
  expect(describeResult(data).text).toContain('在线讲解未完成')
  expect(screen.getByText(stack().quote)).toBeTruthy()
  expect(screen.getByText(/用量未知/)).toBeTruthy()
})

it('9 · a 409 stale revision clears result and preview, and explains the reset', async () => {
  const stale = { status: 409, json: () => Promise.resolve({ error: { code: 'STALE_REVISION', message: '资料已更新，请刷新后查看最新内容' } }),
    headers: new Headers(), ok: false }
  const send = vi.fn()
    .mockResolvedValueOnce(Response.json(base({ evidence: [stack()], remote_preview: {
      provider: 'AI Store', token: 'p', snippets: ['一段'], max_calls: 1, idempotency_key: 'k' } })))
    .mockResolvedValueOnce(stale)
  vi.stubGlobal('fetch', send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('问题'), { target: { value: '比较栈与普通队列' } })
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  await screen.findByText('一段') // preview shown
  fireEvent.click(screen.getByRole('button', { name: '同意本次在线讲解' }))
  expect(await screen.findByText(/资料版本发生变化/)).toBeTruthy()
  expect(screen.queryByText('一段')).toBeNull()               // preview removed
  expect(screen.queryByText(stack().quote)).toBeNull()       // old answers dropped
  expect(screen.getByText(/旧的在线讲解预览与授权已清除/)).toBeTruthy()
  vi.unstubAllGlobals()
})

it('10 · an out-of-order stale response is ignored in favour of the latest', async () => {
  let releaseFirst: (value: Response) => void
  const first = new Promise<Response>(resolve => { releaseFirst = resolve })
  const send = vi.fn()
    .mockReturnValueOnce(first)
    .mockResolvedValueOnce(Response.json(base({ evidence: [queue()] })))
  vi.stubGlobal('fetch', send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()} />)
  const input = screen.getByLabelText('问题')
  fireEvent.change(input, { target: { value: '第一问' } })
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  fireEvent.change(input, { target: { value: '比较栈与普通队列' } })   // cancels the pending request
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  await screen.findByText(queue().quote)
  releaseFirst!(Response.json(base({ evidence: [stack()] })))          // late arrival of the old ask
  await new Promise(wait => setTimeout(wait, 0))
  expect(screen.queryByText(stack().quote)).toBeNull()                // must not overwrite
  expect(screen.getByText(queue().quote)).toBeTruthy()
  vi.unstubAllGlobals()
})

it('11 · switching the course clears old results and previews', async () => {
  const send = vi.fn().mockResolvedValue(Response.json(base({
    evidence: [stack()], remote_preview: { provider: 'AI Store', token: 'p', snippets: ['旧预览片段'], max_calls: 1, idempotency_key: 'k' } })))
  vi.stubGlobal('fetch', send)
  const view = render(<Ask path="/courses/a" revision={1} view={vi.fn()} close={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('问题'), { target: { value: '栈' } })
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  await screen.findByText('旧预览片段')
  view.rerender(<Ask path="/courses/b" revision={1} view={vi.fn()} close={vi.fn()} />)
  expect(screen.queryByText('旧预览片段')).toBeNull()
  expect(screen.queryByText(stack().quote)).toBeNull()
  vi.unstubAllGlobals()
})

it('12 · refusing consent keeps every local result readable', async () => {
  const send = vi.fn().mockResolvedValue(Response.json(base({
    evidence: [stack()], remote_preview: { provider: 'AI Store', token: 'p', snippets: ['片段一'], max_calls: 1, idempotency_key: 'k' } })))
  vi.stubGlobal('fetch', send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('问题'), { target: { value: '栈的定义' } })
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  fireEvent.click(await screen.findByRole('button', { name: '仅用本地结果' }))
  expect(screen.queryByText('片段一')).toBeNull()
  expect(screen.getByText(stack().quote)).toBeTruthy()
  expect(send).toHaveBeenCalledTimes(1) // declining sends nothing
  vi.unstubAllGlobals()
})

it('13 · no remote request is ever made without an explicit approval', async () => {
  const send = vi.fn().mockResolvedValue(Response.json(base({ evidence: [stack()] })))
  vi.stubGlobal('fetch', send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()} />)
  fireEvent.click(screen.getByText('解释'))
  fireEvent.change(screen.getByLabelText('问题'), { target: { value: '解释栈' } })
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  await waitFor(() => expect(send).toHaveBeenCalledTimes(1))
  expect(JSON.parse(send.mock.calls[0][1].body).allow_remote).toBe(false)
  vi.unstubAllGlobals()
})

it('15 · keyboard: Esc closes the drawer and Tab stays usable, focus returns to the trigger', () => {
  const close = vi.fn()
  const trigger = document.createElement('button')
  document.body.append(trigger)
  trigger.focus()
  const view = render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={close} />)
  const dialog = screen.getByRole('dialog')
  expect(dialog).toBeTruthy()
  // intent toggles are reachable and announce their pressed state
  const compare = screen.getByRole('button', { name: '对比' })
  expect(compare.getAttribute('aria-pressed')).toBe('false')
  fireEvent.click(compare)
  expect(screen.getByRole('button', { name: '对比' }).getAttribute('aria-pressed')).toBe('true')
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(close).toHaveBeenCalledOnce()
  view.unmount()
  expect(document.activeElement).toBe(trigger)
  trigger.remove()
})

it('network failure reports connection loss and keeps trustworthy evidence', async () => {
  const send = vi.fn()
    .mockResolvedValueOnce(Response.json(base({ evidence: [stack()] })))
    .mockRejectedValueOnce(new TypeError('Failed to fetch')) // ApiError status 0 comes via api() wrapper
  vi.stubGlobal('fetch', send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('问题'), { target: { value: '栈' } })
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  await screen.findByText(stack().quote)
  // changing nothing else, approve a preview-less second call through retry:
  // simulate the retry button failing at the transport level
  fireEvent.click(screen.getByRole('button', { name: '本地查证' }))
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2))
  // client.ts maps fetch rejections to "连接中断，请检查本地服务后重试。"
  expect((await screen.findByRole('alert')).textContent).toContain('连接中断')
  expect(screen.getByText('下方保留上次查证结果，本次未能核对最新版本。')).toBeTruthy()
  expect(screen.queryByText(/仍然有效|有效版本/)).toBeNull()
  expect(screen.getByText(stack().quote)).toBeTruthy() // prior local result preserved
  vi.unstubAllGlobals()
})

it('keeps distant reversed quotes independently accessible across A/B/A and versions', () => {
  const evidence = [
    stack({ id: 'late', start: 900, end: 902, quote: '页尾' }),
    stack({ id: 'early', start: 1, end: 3, quote: '页首' }),
    queue(), stack(), stack({ id: 'older', version: 2 }),
  ]
  const groups = evidenceGroups(evidence)
  expect(groups.map(g => g.items.length)).toEqual([2, 1, 1, 1])
  expect(new Set(groups.map(g => g.key)).size).toBe(4)
  const view = vi.fn()
  render(<AnswerPanel data={base({ evidence })} view={view} />)
  expect(screen.queryByText(/连续/)).toBeNull()
  screen.getAllByRole('button', { name: /^查看原页/ }).forEach(button => fireEvent.click(button))
  expect(view.mock.calls.flat()).toEqual(evidence.map(item => item.id))
})
