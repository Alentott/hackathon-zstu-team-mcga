/**
 * T11 Learning Setup - API Types
 *
 * Discovery and batch-confirm shapes are derived from the generated contract
 * in api/schema.d.ts (contracts/openapi.json) so the view types cannot drift
 * from the backend again. The backend sends:
 *   - sections[].path: string[] with a display `label`
 *   - candidates[].section_path: string[]
 *   - warnings: string[] (e.g. "EMPTY_INDEX", "AMBIGUOUS_TITLE")
 *
 * Question-drafts types stay hand-written: the pinned schema.d.ts predates
 * the /question-drafts and /question-pairs endpoints, so there is nothing
 * generated to reuse yet. They mirror backend/app/api/learning.py exactly.
 */

import type { components, paths } from '../../api/schema'

type Discover200 =
  paths['/api/v1/courses/{cid}/discover']['post']['responses'][200]['content']['application/json']
type BatchRequest = components['schemas']['BatchConfirmRequest']
type BatchResult = components['schemas']['BatchConfirmResult']

// POST /discover response (generated contract)
export type DiscoverResponse = Discover200
export type Section = components['schemas']['DiscoverySection']
export type Candidate = components['schemas']['CandidateDetail']
export type CandidateEvidence = components['schemas']['Evidence']

/** Stable grouping key for a section path. Equal arrays must map to equal
 * keys even when they are different objects (JSON responses always are).
 * An empty path is the dedicated 未分节 group. */
export const UNSORTED = '__unsorted__'
export function sectionKey(path: readonly string[] | undefined | null): string {
  if (!path || path.length === 0) return UNSORTED
  return JSON.stringify(path)
}

// POST /concepts/batch request
export type BatchConfirmRequest = BatchRequest

// POST /concepts/batch response
export type BatchConfirmResponse = BatchResult

// POST /question-drafts request
export interface QuestionDraftsRequest {
  revision: number
  concept_ids: string[]
}

// POST /question-drafts response
export interface QuestionDraftsResponse {
  revision: number
  pairs: QuestionPair[]
  skipped: SkippedConcept[]
}

export interface QuestionPair {
  concept_id: string
  pair_id: string
  title: string
  evidence_ids: string[]
  initial: Question
  variant: Question
}

export interface Question {
  prompt: string
  choices: Choice[]
  answer_id: string
  explanation: string
}

export interface Choice {
  id: string
  text: string
}

export interface SkippedConcept {
  concept_id: string
  reason: SkipReason
}

export type SkipReason =
  | 'INSUFFICIENT_EVIDENCE'
  | 'AMBIGUOUS'
  | 'NO_DISTRACTOR'
  | 'ALREADY_PAIRED'
  | 'EXISTING_QUESTION'
  | 'OUT_OF_SCOPE'

// POST /question-pairs request
export interface QuestionPairConfirmRequest {
  revision: number
  concept_id: string
  pair_id: string
}

// POST /question-pairs response
export interface QuestionPairConfirmResponse {
  revision: number
  concept_id: string
  pair_id: string
  initial_id: string
  variant_id: string
}
