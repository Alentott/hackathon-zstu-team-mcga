export type MapMode = 'strict' | 'tutor'
export type MapStatus = 'structural' | 'pending' | 'verified' | 'conflict' | 'supplement'
export type MapKind = 'group' | 'concept' | 'condition' | 'example' | 'exercise' | 'supplement'

export interface MapRef {
  source_id: string
  version: number
  ordinal: number
  span_id: string
  start: number
  end: number
  quote: string
}

export interface MapNode {
  id: string
  parent_id: string | null
  kind: MapKind
  title: string
  summary: string
  status: MapStatus
  refs: MapRef[]
}

export interface MapSnapshot {
  schema_version: 1
  mode: MapMode
  revision: number
  root_id: string
  nodes: MapNode[]
  links: unknown[]
  coverage: {selected: number, processed: number, filtered: number, pending: number}
  snapshot_id?: string
  stale?: boolean
  origin?: string
}

export interface SamplePage {
  source_id: string
  role: string
  version: number
  ordinal: number
  pdf_page: number | null
  printed_label: string | null
  text: string
  name: string
}

export interface SamplePayload {
  origin: string
  label: string
  pages: SamplePage[]
  snapshot: MapSnapshot
}

export interface SourceItem {
  id: string
  name: string
  role: 'textbook' | 'slides' | 'exercise'
  kind: 'pdf' | 'text'
  version: number
  page_count: number
  empty_ordinals: number[]
}

export interface JobView {
  job_id: string
  state: string
  revision: number
  mode: MapMode
  detail: 'brief' | 'standard'
  progress: {done: number, total: number}
  usage: {calls: number}
  snapshot_id: string | null
  next_action: {step_id: string, stage: string} | null
  error_code: string | null
  plan: {step_id: string, stage: string}[]
}

export interface PreviewView {
  job_id: string
  step_id: string
  stage: string
  provider: string
  model: string
  outbound_preview: string
  snippets: string[]
  derived: unknown[]
  budget: {input_cap: number, output_cap: number, calls_used: number, calls_cap: number}
  consent_token: string
  idempotency_key: string
  expires_at: string
}

export const STATUS_LABEL: Record<MapStatus, string> = {
  structural: '分组',
  pending: '待核',
  verified: '原文',
  conflict: '冲突',
  supplement: 'AI 补充',
}

export const STAGE_LABEL: Record<string, string> = {
  map_outline: '整理提纲',
  map_read: '阅读资料',
  map_merge: '整理分支',
  map_check: '独立复核',
  map_fix: '修正问题分支',
}
