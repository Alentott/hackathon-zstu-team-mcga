/**
 * T11 Learning Setup - API Types
 *
 * Temporary DTOs for T10/T11 interfaces. These will be replaced by generated types
 * from contracts/openapi.json once T10 integration is complete.
 */

// POST /discover response
export interface DiscoverResponse {
  revision: number
  source_id: string
  source_version: number
  sections: Section[]
  candidates: Candidate[]
  warnings: string[]
  total: number
  truncated?: boolean
}

export interface Section {
  path: string
  title: string
  aliases?: string[]
}

export interface Candidate {
  candidate_id: string
  title: string
  aliases?: string[]
  section_path?: string
  reason: string
  evidence: CandidateEvidence[]
  already_confirmed: boolean
}

// Simplified evidence for candidate display
export interface CandidateEvidence {
  id: string
  source_id: string
  pdf_page: number | null
  printed_label: string | null
  quote: string
}

export interface Warning {
  label: string
  evidence_ids: string[]
}

// POST /concepts/batch request
export interface BatchConfirmRequest {
  revision: number
  source_id: string
  items: Array<{ candidate_id: string }>
}

// POST /concepts/batch response
export interface BatchConfirmResponse {
  revision: number
  created_count: number
  mapping: Array<{
    candidate_id: string
    concept_id: string
  }>
}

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
