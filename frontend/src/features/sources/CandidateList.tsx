import { useState, useRef, useMemo } from 'react'
import { Check, ChevronDown, ChevronRight, FileText } from 'lucide-react'
import { useMaterials } from './materials'
import { batchConfirmConcepts } from './discovery'
import { sectionKey, UNSORTED } from './types'
import type { DiscoverResponse, Candidate } from './types'

interface Props {
  data: DiscoverResponse
  onConfirm: (revision: number, mapping: Array<{ candidate_id: string; concept_id: string }>) => void
  onCancel: () => void
}

const MAX_SELECTIONS = 50

export default function CandidateList({ data, onConfirm, onCancel }: Props) {
  const { base, course, locked, open } = useMaterials()
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [confirming, setConfirming] = useState(false)
  const [collapsedSections, setCollapsedSections] = useState<Set<string>>(new Set())
  const [error, setError] = useState('')

  // Monotonic request sequence
  const requestSeq = useRef(0)
  const activeController = useRef<AbortController | null>(null)

  // Reset selection/expansion when the source (or course revision snapshot) changes.
  const scope = `${data.source_id}@${data.source_version}`
  const lastScope = useRef(scope)
  if (lastScope.current !== scope) {
    lastScope.current = scope
    setSelectedIds(new Set())
    setCollapsedSections(new Set())
    setError('')
  }

  // Group candidates by section path VALUE. The backend sends equal paths as
  // distinct array objects after JSON parsing, so keying on the array itself
  // never matches; key on the serialized value instead.
  const groupedCandidates = useMemo(() => {
    const groups = new Map<string, Candidate[]>()

    // Initialize with all sections in order
    for (const section of data.sections) {
      groups.set(sectionKey(section.path), [])
    }

    // Add candidates to their sections
    for (const candidate of data.candidates) {
      const key = sectionKey(candidate.section_path)
      const bucket = groups.get(key)
      if (bucket) {
        bucket.push(candidate)
      } else {
        groups.set(key, [candidate])
      }
    }

    // Keep 未分节 last regardless of arrival order
    const entries = [...groups.entries()].filter(([k]) => k !== UNSORTED)
    const unsorted = groups.get(UNSORTED)
    if (unsorted) entries.push([UNSORTED, unsorted])
    return entries
  }, [data.sections, data.candidates])

  // Display label per group key: prefer the backend section label, else derive
  // from the path, else fall back to the unknown-path group header.
  const labels = useMemo(() => {
    const map = new Map<string, string>()
    for (const section of data.sections) {
      map.set(sectionKey(section.path), section.label || section.path.join(' / '))
    }
    for (const candidate of data.candidates) {
      const key = sectionKey(candidate.section_path)
      if (!map.has(key)) {
        map.set(key, candidate.section_path?.length ? candidate.section_path.join(' / ') : '未分节内容')
      }
    }
    return map
  }, [data.sections, data.candidates])

  const selectedCount = selectedIds.size
  const canConfirm = selectedCount > 0 && !confirming && !locked

  // Toggle selection of a candidate
  const toggleCandidate = (candidateId: string) => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      if (next.has(candidateId)) {
        next.delete(candidateId)
      } else {
        if (next.size >= MAX_SELECTIONS) {
          setError(`最多只能选择 ${MAX_SELECTIONS} 个知识点，请先取消一些再选择。`)
          return prev
        }
        next.add(candidateId)
        setError('')
      }
      return next
    })
  }

  // Select all candidates in current view
  const selectAllVisible = () => {
    const visibleIds = data.candidates
      .filter(c => !c.already_confirmed)
      .map(c => c.candidate_id)

    setSelectedIds(prev => {
      const next = new Set(prev)
      for (const id of visibleIds) {
        if (next.size < MAX_SELECTIONS) {
          next.add(id)
        }
      }
      return next
    })
  }

  // Clear all selections
  const clearSelections = () => {
    setSelectedIds(new Set())
    setError('')
  }

  // Toggle section expansion (default expanded; track the collapsed minority)
  const toggleSection = (key: string) => {
    setCollapsedSections(prev => {
      const next = new Set(prev)
      if (next.has(key)) {
        next.delete(key)
      } else {
        next.add(key)
      }
      return next
    })
  }

  // Batch confirm selected candidates
  const handleConfirm = async () => {
    if (!canConfirm) return

    const controller = new AbortController()
    activeController.current = controller
    const seq = ++requestSeq.current

    setConfirming(true)
    setError('')

    try {
      const items = Array.from(selectedIds).map(candidate_id => ({ candidate_id }))
      const result = await batchConfirmConcepts(
        course.id,
        { revision: data.revision, source_id: data.source_id, items },
        undefined,
        controller.signal
      )

      if (controller.signal.aborted || seq !== requestSeq.current) return

      onConfirm(result.revision, result.mapping)
    } catch (reason) {
      if (controller.signal.aborted || seq !== requestSeq.current) return

      const msg = reason instanceof Error ? reason.message : '确认失败，请重试。'
      setError(msg)

      // On 409 conflict, refresh and let user re-confirm
      if ((reason as any)?.status === 409) {
        setError('课程版本已变化，正在重新读取。请核对后再提交。')
      }
    } finally {
      activeController.current = null
      setConfirming(false)
    }
  }

  // Render evidence card for a candidate
  const renderEvidence = (candidate: Candidate) => {
    if (!candidate.evidence || candidate.evidence.length === 0) {
      return <p className="muted">暂无原文证据</p>
    }

    return (
      <div className="evidence-list">
        {candidate.evidence.map((ev, idx) => (
          <div key={ev.id} className="evidence-item">
            <button
              className="text-btn small"
              onClick={() => open(ev.id)}
              aria-label={`查看第 ${ev.pdf_page || idx + 1} 页原文`}
            >
              <FileText size={14} />
              {ev.pdf_page != null ? `PDF 第 ${ev.pdf_page} 页` : `证据 ${idx + 1}`}
            </button>
            {ev.printed_label && (
              <span className="muted">（印刷第 {ev.printed_label} 页）</span>
            )}
            {ev.quote && (
              <blockquote className="evidence-quote">
                {typeof ev.quote === 'string'
                  ? (ev.quote.length > 200 ? ev.quote.slice(0, 200) + '…' : ev.quote)
                  : ''}
              </blockquote>
            )}
          </div>
        ))}
      </div>
    )
  }

  return (
    <div className="candidate-list">
      {error && (
        <div role="alert" className="error">
          {error}
        </div>
      )}

      {/* Selection controls */}
      <div className="row spread candidate-controls">
        <div>
          <strong>已选 {selectedCount} / {MAX_SELECTIONS}</strong>
          {selectedCount > 0 && (
            <>
              {' '}
              <button className="btn small" onClick={clearSelections}>
                清空
              </button>
            </>
          )}
        </div>
        <div>
          <button className="btn small" onClick={selectAllVisible} disabled={confirming}>
            全选本页
          </button>
        </div>
      </div>

      {/* Candidates grouped by section path value */}
      <div className="sections-list">
        {groupedCandidates.map(([key, candidates]) => {
          const isExpanded = !collapsedSections.has(key)
          const label = key === UNSORTED ? '未分节内容' : labels.get(key) || key

          return (
            <div key={key} className="section-group">
              {key !== UNSORTED ? (
                <button
                  className="section-header row"
                  onClick={() => toggleSection(key)}
                  aria-expanded={isExpanded}
                >
                  {isExpanded ? <ChevronDown size={18} /> : <ChevronRight size={18} />}
                  <h3>{label}</h3>
                </button>
              ) : (
                <div className="section-header">
                  <h3>未分节内容</h3>
                </div>
              )}

              {isExpanded && (
                <div className="candidates">
                  {candidates.length === 0 ? (
                    <p className="muted">本节暂无候选知识点</p>
                  ) : (
                    candidates.map(candidate => (
                      <div
                        key={candidate.candidate_id}
                        className={`candidate-card ${candidate.already_confirmed ? 'confirmed' : ''} ${selectedIds.has(candidate.candidate_id) ? 'selected' : ''}`}
                      >
                        <div className="candidate-header row">
                          <label className="checkbox-label">
                            <input
                              type="checkbox"
                              checked={selectedIds.has(candidate.candidate_id)}
                              disabled={candidate.already_confirmed || confirming}
                              onChange={() => toggleCandidate(candidate.candidate_id)}
                              aria-label={`选择知识点：${candidate.title}`}
                            />
                            <Check size={16} />
                          </label>

                          <div className="candidate-info">
                            <strong>{candidate.title}</strong>
                            {candidate.aliases && candidate.aliases.length > 0 && (
                              <span className="muted">（{candidate.aliases.join('、')}）</span>
                            )}
                            {candidate.reason && (
                              <p className="candidate-reason muted">{candidate.reason}</p>
                            )}
                          </div>

                          {candidate.already_confirmed && (
                            <span className="badge confirmed-badge">已确认</span>
                          )}
                        </div>

                        {renderEvidence(candidate)}
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* Action buttons */}
      <div className="row candidate-actions">
        <button
          className="btn primary"
          disabled={!canConfirm}
          onClick={handleConfirm}
        >
          {confirming ? '确认中…' : `确认 ${selectedCount} 个知识点`}
        </button>
        <button className="btn" onClick={onCancel} disabled={confirming}>
          取消
        </button>
      </div>
    </div>
  )
}
