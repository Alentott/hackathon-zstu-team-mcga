/**
 * T11 Discovery API Adapter Tests
 *
 * Tests for the thin API adapter layer using Vitest mocks.
 * Covers normal flows, network errors, idempotency, and 409 conflicts.
 */

import { sectionKey } from './types'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import * as client from '../../api/client'
import {
  discover,
  batchConfirmConcepts,
  getQuestionDrafts,
  confirmQuestionPair,
} from './discovery'

// Mock the client module
vi.mock('../../api/client', () => ({
  api: vi.fn(),
  post: vi.fn(),
  key: vi.fn(() => 'test-key-123'),
}))

describe('discovery API adapter', () => {
  const mockPost = vi.mocked(client.post)
  const cid = 'test-course-id'

  beforeEach(() => {
    vi.clearAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('groups equal path arrays by value while retaining the section label', async () => {
    mockPost.mockResolvedValueOnce({
      sections: [{ path: ['1', '2'], label: '正文' }],
      candidates: [{ section_path: ['1', '2'] }, { section_path: ['1,2'] }],
    })
    const data = await discover(cid, { revision: 1, source_id: 's' })
    expect(data.sections[0].label).toBe('正文')
    expect(sectionKey(data.candidates[0].section_path)).toBe(sectionKey(data.sections[0].path))
    expect(sectionKey(data.candidates[1].section_path)).not.toBe(sectionKey(data.sections[0].path))
  })

  describe('API path prefix', () => {
    it('should use /courses prefix (client adds /api/v1)', async () => {
      mockPost.mockResolvedValueOnce({
        revision: 1,
        source_id: 'src-123',
        source_version: 1,
        sections: [],
        candidates: [],
        warnings: [],
        total: 0,
      })

      await discover(cid, { revision: 1, source_id: 'src-123' })

      // Verify the path starts with /courses (client.ts will prepend /api/v1)
      expect(mockPost).toHaveBeenCalledWith(
        `/courses/${cid}/discover`,
        expect.any(Object),
        expect.any(String),
        undefined
      )
    })
  })

  describe('discover', () => {
    it('should call POST /discover with correct parameters', async () => {
      const mockResponse = {
        revision: 1,
        source_id: 'src-123',
        source_version: 1,
        sections: [],
        candidates: [],
        warnings: [],
        total: 0,
      }

      mockPost.mockResolvedValueOnce(mockResponse)

      const result = await discover(cid, {
        revision: 1,
        source_id: 'src-123',
      })

      expect(mockPost).toHaveBeenCalledWith(
        `/courses/${cid}/discover`,
        { revision: 1, source_id: 'src-123' },
        'test-key-123',
        undefined
      )
      expect(result).toEqual(mockResponse)
    })

    it('should include offset parameter when provided', async () => {
      mockPost.mockResolvedValueOnce({
        revision: 1,
        source_id: 'src-123',
        source_version: 1,
        sections: [],
        candidates: [],
        warnings: [],
        total: 0,
      })

      await discover(cid, {
        revision: 1,
        source_id: 'src-123',
        offset: 100,
      })

      expect(mockPost).toHaveBeenCalledWith(
        expect.any(String),
        expect.objectContaining({ offset: 100 }),
        expect.any(String),
        undefined
      )
    })

    it('should propagate network errors', async () => {
      const error = new Error('Network error')
      mockPost.mockRejectedValueOnce(error)

      await expect(discover(cid, { revision: 1, source_id: 'src-123' }))
        .rejects.toThrow('Network error')
    })
  })

  describe('batchConfirmConcepts', () => {
    it('should call POST /concepts/batch with correct parameters', async () => {
      const mockResponse = {
        revision: 2,
        created_count: 3,
        mapping: [
          { candidate_id: 'c1', concept_id: 'k1' },
          { candidate_id: 'c2', concept_id: 'k2' },
        ],
      }

      mockPost.mockResolvedValueOnce(mockResponse)

      const result = await batchConfirmConcepts(cid, {
        revision: 1,
        source_id: 'src-123',
        items: [
          { candidate_id: 'c1' },
          { candidate_id: 'c2' },
        ],
      })

      expect(mockPost).toHaveBeenCalledWith(
        `/courses/${cid}/concepts/batch`,
        {
          revision: 1,
          source_id: 'src-123',
          items: [
            { candidate_id: 'c1' },
            { candidate_id: 'c2' },
          ],
        },
        'test-key-123',
        undefined
      )
      expect(result).toEqual(mockResponse)
    })

    it('should use custom approval key when provided', async () => {
      mockPost.mockResolvedValueOnce({
        revision: 2,
        created_count: 1,
        mapping: [],
      })

      await batchConfirmConcepts(cid, {
        revision: 1,
        source_id: 'src-123',
        items: [{ candidate_id: 'c1' }],
      }, 'custom-key-456')

      expect(mockPost).toHaveBeenCalledWith(
        expect.any(String),
        expect.any(Object),
        'custom-key-456',
        undefined
      )
    })

    it('should handle 409 conflict errors', async () => {
      const error = new Error('Stale revision')
      Object.assign(error, { status: 409 })
      mockPost.mockRejectedValueOnce(error)

      await expect(batchConfirmConcepts(cid, {
        revision: 1,
        source_id: 'src-123',
        items: [{ candidate_id: 'c1' }],
      })).rejects.toThrow('Stale revision')
    })
  })

  describe('getQuestionDrafts', () => {
    it('should call POST /question-drafts with correct parameters', async () => {
      const mockResponse = {
        revision: 2,
        pairs: [],
        skipped: [],
      }

      mockPost.mockResolvedValueOnce(mockResponse)

      const result = await getQuestionDrafts(cid, {
        revision: 2,
        concept_ids: ['k1', 'k2'],
      })

      expect(mockPost).toHaveBeenCalledWith(
        `/courses/${cid}/question-drafts`,
        { revision: 2, concept_ids: ['k1', 'k2'] },
        'test-key-123',
        undefined
      )
      expect(result).toEqual(mockResponse)
    })

    it('should handle empty concept_ids array', async () => {
      mockPost.mockResolvedValueOnce({
        revision: 2,
        pairs: [],
        skipped: [],
      })

      const result = await getQuestionDrafts(cid, {
        revision: 2,
        concept_ids: [],
      })

      expect(result.pairs).toEqual([])
      expect(result.skipped).toEqual([])
    })
  })

  describe('confirmQuestionPair', () => {
    it('should call POST /question-pairs with correct parameters', async () => {
      const mockResponse = {
        revision: 3,
        concept_id: 'k1',
        pair_id: 'p1',
        initial_id: 'q1',
        variant_id: 'q2',
      }

      mockPost.mockResolvedValueOnce(mockResponse)

      const result = await confirmQuestionPair(cid, {
        revision: 2,
        concept_id: 'k1',
        pair_id: 'p1',
      })

      expect(mockPost).toHaveBeenCalledWith(
        `/courses/${cid}/question-pairs`,
        { revision: 2, concept_id: 'k1', pair_id: 'p1' },
        'test-key-123',
        undefined
      )
      expect(result).toEqual(mockResponse)
    })

    it('should increment revision on success', async () => {
      mockPost.mockResolvedValueOnce({
        revision: 3,
        concept_id: 'k1',
        pair_id: 'p1',
        initial_id: 'q1',
        variant_id: 'q2',
      })

      const result = await confirmQuestionPair(cid, {
        revision: 2,
        concept_id: 'k1',
        pair_id: 'p1',
      })

      expect(result.revision).toBe(3)
      expect(result.revision).toBeGreaterThan(2)
    })

    it('should use custom approval key when provided', async () => {
      mockPost.mockResolvedValueOnce({
        revision: 3,
        concept_id: 'k1',
        pair_id: 'p1',
        initial_id: 'q1',
        variant_id: 'q2',
      })

      await confirmQuestionPair(cid, {
        revision: 2,
        concept_id: 'k1',
        pair_id: 'p1',
      }, 'custom-key-789')

      expect(mockPost).toHaveBeenCalledWith(
        expect.any(String),
        expect.any(Object),
        'custom-key-789',
        undefined
      )
    })
  })
})
