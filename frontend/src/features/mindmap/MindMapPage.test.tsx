// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import MindMapPage from './MindMapPage'

const { api } = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('../../api/client', () => ({ api, post: vi.fn(), download: vi.fn() }))
vi.mock('./canvas/CanvasAdapter', () => ({ default: ({ onSelect }: { onSelect: (id: string) => void }) =>
  <button onClick={() => onSelect('n2')}>平均速度节点</button> }))

const course = { id: 'c1', title: '运动学入门', revision: 1, mode: 'custom' } as const
const sample = {
  origin: 'synthetic_fixture', label: '自编示例',
  pages: [{ source_id: 's', role: 'textbook', version: 1, ordinal: 1, pdf_page: 1, printed_label: null,
    text: '📐 位移表示位置的变化。\n平均速度等于位移除以所用时间。', name: '自编教材' }],
  snapshot: {
    schema_version: 1, mode: 'strict', revision: 1, root_id: 'root', links: [],
    coverage: { selected: 1, processed: 1, filtered: 0, pending: 0 },
    nodes: [
      { id: 'root', parent_id: null, kind: 'group', title: '运动学入门', summary: '', status: 'structural', refs: [] },
      { id: 'n2', parent_id: 'root', kind: 'concept', title: '平均速度', summary: '平均速度等于位移除以所用时间。',
        status: 'verified', refs: [{ source_id: 's', version: 1, ordinal: 1, span_id: 't1', start: 13, end: 28,
          quote: '平均速度等于位移除以所用时间。' }] },
    ],
  },
}

afterEach(() => { cleanup(); vi.resetAllMocks() })

it('opens the synthetic sample without credentials and can hide the explanation', async () => {
  api.mockImplementation(async (path: string) => {
    if (path.endsWith('/sources')) return { items: [] }
    if (path.endsWith('/snapshots')) return { items: [] }
    if (path === '/mindmaps/sample') return sample
    throw new Error(path)
  })
  render(<MindMapPage course={course} onAsk={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: '查看示例' }))
  expect(await screen.findByText('自编示例 · 与课程数据隔离，不代表真实生成结果。')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '平均速度节点' }))
  expect(screen.getByRole('heading', { name: '平均速度' })).toBeTruthy()
  expect(screen.getAllByText('平均速度等于位移除以所用时间。').length).toBeGreaterThan(0)
  fireEvent.click(screen.getByRole('button', { name: '遮盖解释' }))
  expect(screen.getByRole('button', { name: '显示解释' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '显示解释' }))
  expect(screen.getByRole('button', { name: '遮盖解释' })).toBeTruthy()
})
