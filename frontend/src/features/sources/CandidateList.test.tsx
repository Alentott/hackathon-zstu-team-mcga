// @vitest-environment jsdom
/**
 * P0 regression: candidate grouping must key on section_path VALUES, not
 * array references. Fixtures use the real backend DiscoverResult shape
 * (path: string[], label: string) and are round-tripped through JSON so
 * every equal path is a distinct object, exactly like a parsed response.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import CandidateList from './CandidateList'
import { Materials } from './materials'
import { batchConfirmConcepts } from './discovery'
import type { DiscoverResponse } from './types'

vi.mock('./discovery', () => ({ batchConfirmConcepts: vi.fn(), discover: vi.fn() }))
const mockBatch = vi.mocked(batchConfirmConcepts)

const CH = '第 5 章 栈与队列'

function cand(id: string, title: string, sectionPath: string[], confirmed = false) {
  return {
    candidate_id: id,
    title,
    aliases: id === 'c1' ? ['stack'] : [],
    section_path: sectionPath,
    reason: '定义块',
    evidence: [{
      id: `ev-${id}`, source_id: 's1', name: 'hello-ch5.pdf', role: 'textbook' as const,
      version: 1, ordinal: 2, pdf_page: 2, printed_label: '85', start: 0, end: 10,
      quote: `${title}（${id}）是一种数据结构。`,
    }],
    already_confirmed: confirmed,
  }
}

/** Real-shape fixture, JSON round-tripped so equal paths are distinct objects. */
function fixture(over: Partial<DiscoverResponse> = {}): DiscoverResponse {
  return JSON.parse(JSON.stringify({
    revision: 2,
    source_id: 's1',
    source_version: 1,
    sections: [
      { path: [CH], label: CH },
      { path: [CH, '5.1 栈'], label: `${CH} / 5.1 栈` },
      { path: [CH, '5.2 队列'], label: `${CH} / 5.2 队列` },
      { path: ['第 6 章 其他', '5.1 栈'], label: `第 6 章 其他 / 5.1 栈` },
    ],
    candidates: [
      cand('c1', '栈', [CH, '5.1 栈']),
      cand('c2', '队列', [CH, '5.2 队列']),
      cand('c3', '双向队列', [CH, '5.2 队列']),
    ],
    warnings: [],
    total: 3,
    truncated: false,
    ...over,
  }))
}

const context = (over: object = {}) => ({
  base: '/courses/c1',
  course: { id: 'c1', title: '数据结构', revision: 2, mode: 'custom' },
  sources: [],
  map: { revision: 2, nodes: [], edges: [], warnings: [] },
  locked: false,
  begin: () => true,
  end: vi.fn(),
  refresh: vi.fn(),
  saved: vi.fn(),
  open: vi.fn(),
  learningSetupTrigger: null,
  setLearningSetupTrigger: vi.fn(),
  ...over,
})

function mount(data: DiscoverResponse, props: object = {}) {
  const onConfirm = vi.fn()
  const onCancel = vi.fn()
  const view = render(
    <Materials.Provider value={context() as never}>
      <CandidateList data={data} onConfirm={onConfirm} onCancel={onCancel} {...props} />
    </Materials.Provider>
  )
  return { onConfirm, onCancel, ...view }
}

const box = (title: string) => screen.getByLabelText(`选择知识点：${title}`)

afterEach(() => {
  cleanup()
})

describe('CandidateList grouping contract', () => {
  it('shows 栈、队列、双向队列 from the real chapter shape and checks each individually', () => {
    mount(fixture())
    for (const title of ['栈', '队列', '双向队列']) {
      expect(box(title)).toBeTruthy()
      fireEvent.click(box(title))
    }
    expect(screen.getByText(/已选 3 \/ 50/)).toBeTruthy()
  })

  it('groups equal paths from different objects under one section header', () => {
    mount(fixture())
    // candidate section_path arrays !== sections[].path arrays, but same value
    expect(screen.getAllByText(`${CH} / 5.2 队列`)).toHaveLength(1)
    expect(box('队列')).toBeTruthy()
    expect(box('双向队列')).toBeTruthy()
  })

  it('keeps same-leaf sections under different chapters separate', () => {
    mount(fixture({
      candidates: [
        cand('c1', '栈', [CH, '5.1 栈']),
        cand('c4', '递归栈', ['第 6 章 其他', '5.1 栈']),
      ],
      total: 2,
    }))
    expect(screen.getAllByText(`${CH} / 5.1 栈`)).toHaveLength(1)
    expect(screen.getAllByText(`第 6 章 其他 / 5.1 栈`)).toHaveLength(1)
    expect(box('栈')).toBeTruthy()
    expect(box('递归栈')).toBeTruthy()
  })

  it('puts empty-path candidates into 未分节 and keeps them selectable', () => {
    mount(fixture({
      candidates: [cand('c9', '前言术语', [])],
      total: 1,
    }))
    expect(screen.getByText('未分节内容')).toBeTruthy()
    fireEvent.click(box('前言术语'))
    expect(screen.getByText(/已选 1 \/ 50/)).toBeTruthy()
  })

  it('renders unknown section paths with a derived header, expandable and selectable', () => {
    mount(fixture({
      candidates: [cand('c8', '附录术语', ['附录 A'])],
      total: 1,
    }))
    expect(screen.getByText('附录 A')).toBeTruthy()
    fireEvent.click(box('附录术语'))
    expect(screen.getByText(/已选 1 \/ 50/)).toBeTruthy()
  })

  it('resets selection and expansion when switching source', async () => {
    const { rerender } = mount(fixture())
    fireEvent.click(box('栈'))
    expect(screen.getByText(/已选 1 \/ 50/)).toBeTruthy()
    // collapse one section
    fireEvent.click(screen.getAllByText(`${CH} / 5.1 栈`)[0])
    expect(screen.queryByLabelText('选择知识点：栈')).toBeNull()

    rerender(
      <Materials.Provider value={context() as never}>
        <CandidateList
          data={fixture({ source_id: 's2', candidates: [cand('c5', '堆', [CH, '5.1 栈'])], total: 1 })}
          onConfirm={vi.fn()}
          onCancel={vi.fn()}
        />
      </Materials.Provider>
    )
    await waitFor(() => expect(screen.getByText(/已选 0 \/ 50/)).toBeTruthy())
    expect(screen.queryByLabelText('选择知识点：栈')).toBeNull()
    // expansion reset: the new source's section starts expanded
    expect(box('堆')).toBeTruthy()
  })

  it('enforces the 50-selection cap with an explicit error', () => {
    const many = Array.from({ length: 51 }, (_, i) => cand(`m${i}`, `术语${i}`, [CH]))
    mount(fixture({ candidates: many, total: 51 }))
    fireEvent.click(screen.getByRole('button', { name: '全选本页' }))
    expect(screen.getByText(/已选 50 \/ 50/)).toBeTruthy()
    fireEvent.click(screen.getByLabelText('选择知识点：术语50'))
    expect(screen.getByRole('alert').textContent).toContain('最多只能选择 50 个知识点')
    expect(screen.getByText(/已选 50 \/ 50/)).toBeTruthy()
  })

  it('confirms the exact selected candidate ids and reports the new revision', async () => {
    mockBatch.mockResolvedValueOnce({
      revision: 3,
      created_count: 2,
      mapping: [
        { candidate_id: 'c1', concept_id: 'k1' },
        { candidate_id: 'c3', concept_id: 'k3' },
      ],
    })
    const { onConfirm } = mount(fixture())
    fireEvent.click(box('栈'))
    fireEvent.click(box('双向队列'))
    fireEvent.click(screen.getByRole('button', { name: /确认 2 个知识点/ }))
    await waitFor(() => expect(onConfirm).toHaveBeenCalled())
    expect(mockBatch).toHaveBeenCalledWith(
      'c1',
      {
        revision: 2,
        source_id: 's1',
        items: [{ candidate_id: 'c1' }, { candidate_id: 'c3' }],
      },
      undefined,
      expect.any(AbortSignal)
    )
    expect(onConfirm).toHaveBeenCalledWith(3, [
      { candidate_id: 'c1', concept_id: 'k1' },
      { candidate_id: 'c3', concept_id: 'k3' },
    ])
  })

  it('marks already-confirmed candidates as non-selectable', () => {
    mount(fixture({
      candidates: [cand('c1', '栈', [CH, '5.1 栈'], true)],
      total: 1,
    }))
    expect(screen.getByText('已确认')).toBeTruthy()
    expect((box('栈') as HTMLInputElement).disabled).toBe(true)
  })
})
