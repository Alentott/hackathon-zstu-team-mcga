// @vitest-environment jsdom
/**
 * P0 regression: discovery pagination. The backend caps each page at 100
 * candidates (max_candidates=100). LearningSetup must expose "load more"
 * when truncated, request offset=100, dedupe by candidate_id and keep
 * selections valid across the revision check.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import LearningSetup from './LearningSetup'
import { Materials } from './materials'
import * as discovery from './discovery'

vi.mock('./discovery', () => ({
  discover: vi.fn(),
  batchConfirmConcepts: vi.fn(),
}))
const mockDiscover = vi.mocked(discovery.discover)

const CH = '第 5 章'

function cand(i: number) {
  return {
    candidate_id: `c${i}`,
    title: `术语${i}`,
    aliases: [],
    section_path: [CH],
    reason: '定义块',
    evidence: [{
      id: `ev${i}`, source_id: 's1', name: 'x.pdf', role: 'textbook' as const,
      version: 1, ordinal: 1, pdf_page: 1, printed_label: '84', start: 0, end: 5,
      quote: `术语${i}是一种东西。`,
    }],
    already_confirmed: false,
  }
}

function page(offset: number, size: number, total: number) {
  return {
    revision: 2,
    source_id: 's1',
    source_version: 1,
    sections: [{ path: [CH], label: CH }],
    candidates: Array.from({ length: size }, (_, i) => cand(offset + i)),
    warnings: [],
    total,
    truncated: offset + size < total,
  }
}

const context = () => ({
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
})

function mount(props: { revision?: number; sourceId?: string; deduplicated?: boolean } = {}) {
  return render(
    <Materials.Provider value={context() as never}>
      <LearningSetup
        sourceId={props.sourceId ?? 's1'}
        role="textbook"
        revision={props.revision ?? 2}
        deduplicated={props.deduplicated ?? false}
        onClose={vi.fn()}
      />
    </Materials.Provider>
  )
}

afterEach(() => {
  cleanup()
})

describe('LearningSetup discovery pagination', () => {
  it('requests offset=100 for the second page and appends without duplicates', async () => {
    // 113-item fixture: page 1 = 100 candidates, page 2 = 13
    mockDiscover
      .mockResolvedValueOnce(page(0, 100, 113))
      .mockResolvedValueOnce(page(100, 13, 113))
    mount()
    await waitFor(() => expect(screen.getByText(/共 113 个候选知识点/)).toBeTruthy())
    expect(screen.getByText(/已选 0 \/ 50/)).toBeTruthy()
    // first page rendered
    expect(screen.getByLabelText('选择知识点：术语0')).toBeTruthy()
    expect(screen.queryByLabelText('选择知识点：术语100')).toBeNull()
    // truncated notice + load more
    expect(screen.getByText(/结果已截断/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /加载剩余 13 个候选/ }))
    await waitFor(() => expect(mockDiscover).toHaveBeenLastCalledWith(
      'c1',
      { revision: 2, source_id: 's1', offset: 100 },
      expect.any(AbortSignal)
    ))
    await waitFor(() => expect(screen.getByLabelText('选择知识点：术语112')).toBeTruthy())
    // page 2 candidates are now selectable; no duplicate ids
    expect(screen.getAllByLabelText('选择知识点：术语0')).toHaveLength(1)
    fireEvent.click(screen.getByLabelText('选择知识点：术语112'))
    expect(screen.getByText(/已选 1 \/ 50/)).toBeTruthy()
  })

  it('selects candidates from both pages and confirms with exact ids across pages', async () => {
    mockDiscover
      .mockResolvedValueOnce(page(0, 100, 113))
      .mockResolvedValueOnce(page(100, 13, 113))
    vi.mocked(discovery.batchConfirmConcepts).mockResolvedValueOnce({
      revision: 3,
      created_count: 2,
      mapping: [
        { candidate_id: 'c5', concept_id: 'k5' },
        { candidate_id: 'c110', concept_id: 'k110' },
      ],
    })
    mount()
    await waitFor(() => expect(screen.getByText(/共 113 个候选知识点/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /加载剩余 13 个候选/ }))
    await waitFor(() => expect(screen.getByLabelText('选择知识点：术语110')).toBeTruthy())
    fireEvent.click(screen.getByLabelText('选择知识点：术语5'))
    fireEvent.click(screen.getByLabelText('选择知识点：术语110'))
    fireEvent.click(screen.getByRole('button', { name: /确认 2 个知识点/ }))
    await waitFor(() => expect(discovery.batchConfirmConcepts).toHaveBeenCalledWith(
      'c1',
      {
        revision: 2,
        source_id: 's1',
        items: [{ candidate_id: 'c5' }, { candidate_id: 'c110' }],
      },
      undefined,
      expect.any(AbortSignal)
    ))
  })

  it('degrades gracefully when the load-more request fails', async () => {
    mockDiscover
      .mockResolvedValueOnce(page(0, 100, 113))
      .mockRejectedValueOnce(Object.assign(new Error('断网'), { status: 0 }))
    mount()
    await waitFor(() => expect(screen.getByText(/共 113 个候选知识点/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /加载剩余 13 个候选/ }))
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy())
    // first page stays usable
    expect(screen.getByLabelText('选择知识点：术语0')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('选择知识点：术语0'))
    expect(screen.getByText(/已选 1 \/ 50/)).toBeTruthy()
  })

  it('hides the load-more control when the response is not truncated', async () => {
    mockDiscover.mockResolvedValueOnce(page(0, 3, 3))
    mount()
    await waitFor(() => expect(screen.getByText(/共 3 个候选知识点/)).toBeTruthy())
    expect(screen.queryByRole('button', { name: /加载剩余/ })).toBeNull()
    expect(screen.queryByText(/结果已截断/)).toBeNull()
  })
})
