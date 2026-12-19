/**
 * T11 Learning Setup - Thin API Adapter Layer
 *
 * Reuses existing client.ts post, api, key and materials.ts request lifecycle.
 * Uses AbortController and monotonic request sequence numbers to prevent
 * stale writes when switching courses or sources.
 */

import type { components } from '../../api/schema'
import { api, key, post } from '../../api/client'
import type {
  DiscoverResponse,
  BatchConfirmRequest,
  BatchConfirmResponse,
  QuestionDraftsRequest,
  QuestionDraftsResponse,
  QuestionPairConfirmRequest,
  QuestionPairConfirmResponse,
} from './types'

// client.ts api() already prefixes with /api/v1, so paths start with /courses
const basePath = '/courses'

/**
 * Discover candidate knowledge points from a textbook source.
 * Read-only operation that does not modify any data or bump revision.
 */
export async function discover(
  cid: string,
  params: { revision: number; source_id: string; offset?: number },
  signal?: AbortSignal
): Promise<DiscoverResponse> {
  const path = `${basePath}/${encodeURIComponent(cid)}/discover`
  const data = await post<components['schemas']['DiscoverResult']>(path, params, key(), signal)
  const group = (parts: string[]) => parts.length ? JSON.stringify(parts) : '__unsorted__'
  return {
    ...data,
    sections: data.sections.map(s => ({ path: group(s.path), title: s.label })),
    candidates: data.candidates.map(c => ({ ...c, section_path: group(c.section_path) })),
  }
}

/**
 * Confirm multiple candidate knowledge points atomically.
 * All items are validated before any are committed.
 * On success, creates concepts and links atomically, bumps revision once.
 * On failure, zero concepts created, zero links created, revision unchanged.
 */
export async function batchConfirmConcepts(
  cid: string,
  params: BatchConfirmRequest,
  approvalKey?: string,
  signal?: AbortSignal
): Promise<BatchConfirmResponse> {
  const path = `${basePath}/${encodeURIComponent(cid)}/concepts/batch`
  return post<BatchConfirmResponse>(path, params, approvalKey ?? key(), signal)
}

/**
 * Get question drafts for confirmed concepts.
 * Read-only operation, revision unchanged.
 * Returns at most one pair per concept or a skip reason.
 */
export async function getQuestionDrafts(
  cid: string,
  params: QuestionDraftsRequest,
  signal?: AbortSignal
): Promise<QuestionDraftsResponse> {
  const path = `${basePath}/${encodeURIComponent(cid)}/question-drafts`
  return post<QuestionDraftsResponse>(path, params, key(), signal)
}

/**
 * Confirm a single question pair.
 * Client must not submit prompt, answer, evidence or custom version.
 * Success increases revision by one.
 */
export async function confirmQuestionPair(
  cid: string,
  params: QuestionPairConfirmRequest,
  approvalKey?: string,
  signal?: AbortSignal
): Promise<QuestionPairConfirmResponse> {
  const path = `${basePath}/${encodeURIComponent(cid)}/question-pairs`
  return post<QuestionPairConfirmResponse>(path, params, approvalKey ?? key(), signal)
}
