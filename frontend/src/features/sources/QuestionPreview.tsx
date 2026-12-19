import { useEffect, useRef, useState } from 'react'
import { ArrowRight, CheckCircle2, ChevronDown, ChevronUp, FileSearch, RotateCcw } from 'lucide-react'
import { useMaterials } from './materials'
import { getQuestionDrafts, confirmQuestionPair } from './discovery'
import type { QuestionPair, SkippedConcept } from './types'

interface Props {
  cid: string
  revision: number
  onComplete: () => void
  onBack: () => void
}

export default function QuestionPreview({ cid, revision, onComplete, onBack }: Props) {
  const { course, map, locked, open, refresh, saved } = useMaterials()
  const [pairs, setPairs] = useState<QuestionPair[]>([])
  const [skipped, setSkipped] = useState<SkippedConcept[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState<string | null>(null) // concept_id being saved
  const [expandedAnswers, setExpandedAnswers] = useState<Set<string>>(new Set())

  // Track remaining concept IDs to fetch
  const [remainingConceptIds, setRemainingConceptIds] = useState<string[]>([])

  // Monotonic request sequence
  const requestSeq = useRef(0)
  const activeController = useRef<AbortController | null>(null)

  // Initial fetch of question drafts
  useEffect(() => {
    const controller = new AbortController()
    activeController.current = controller
    const seq = ++requestSeq.current

    setLoading(true)
    setError('')

    // Get confirmed concept IDs from map
    const confirmedConceptIds = map.nodes
      .filter(n => n.layer === 'concept')
      .map(n => n.concept_id)
      .slice(0, 50) // Limit to 50

    if (confirmedConceptIds.length === 0) {
      setError('没有已确认的知识点，请先确认知识点。')
      setLoading(false)
      return
    }

    setRemainingConceptIds(confirmedConceptIds)

    fetchDrafts(confirmedConceptIds, controller.signal, seq)

    return () => controller.abort()
  }, [cid, revision, map])

  async function fetchDrafts(conceptIds: string[], signal: AbortSignal, seq: number) {
    try {
      const result = await getQuestionDrafts(cid, { revision, concept_ids: conceptIds }, signal)

      if (signal.aborted || seq !== requestSeq.current) return

      setPairs(result.pairs)
      setSkipped(result.skipped)
      setLoading(false)
    } catch (reason) {
      if (signal.aborted || seq !== requestSeq.current) return

      const msg = reason instanceof Error ? reason.message : '无法获取练习题，请重试。'
      setError(msg)
      setLoading(false)
    }
  }

  // Confirm a single question pair
  const handleConfirmPair = async (pair: QuestionPair) => {
    if (saving || locked) return

    const controller = new AbortController()
    activeController.current = controller
    const seq = ++requestSeq.current

    setSaving(pair.concept_id)
    setError('')

    try {
      const result = await confirmQuestionPair(
        cid,
        { revision, concept_id: pair.concept_id, pair_id: pair.pair_id },
        undefined,
        controller.signal
      )

      if (controller.signal.aborted || seq !== requestSeq.current) return

      // Success - update revision and remove confirmed pair
      const newRevision = result.revision
      saved(`已保存概念「${pair.title}」的练习题。`, false)

      // Remove confirmed pair from list
      setPairs(prev => prev.filter(p => p.concept_id !== pair.concept_id))
      setRemainingConceptIds(prev => prev.filter(id => id !== pair.concept_id))

      // Update local revision
      refresh()

      // If no more pairs to confirm, complete
      if (pairs.length <= 1) {
        onComplete()
      }
    } catch (reason) {
      if (controller.signal.aborted || seq !== requestSeq.current) return

      const msg = reason instanceof Error ? reason.message : '保存失败，请重试。'
      setError(msg)

      // On 409 conflict, refresh and re-fetch
      if ((reason as any)?.status === 409) {
        setError('课程版本已变化，正在重新读取。请核对后再提交。')
        refresh()
        // Re-fetch with updated revision
        const newSeq = ++requestSeq.current
        const ctrl = new AbortController()
        activeController.current = ctrl
        fetchDrafts(remainingConceptIds, ctrl.signal, newSeq)
      }
    } finally {
      activeController.current = null
      setSaving(null)
    }
  }

  // Toggle answer visibility
  const toggleAnswer = (pairId: string) => {
    setExpandedAnswers(prev => {
      const next = new Set(prev)
      if (next.has(pairId)) {
        next.delete(pairId)
      } else {
        next.add(pairId)
      }
      return next
    })
  }

  // Render skip reason
  const renderSkipReason = (reason: string) => {
    const messages: Record<string, string> = {
      INSUFFICIENT_EVIDENCE: '缺少能区分的备选概念，可再确认一个知识点',
      AMBIGUOUS: '概念定义不明确，无法生成区分性题目',
      NO_DISTRACTOR: '缺少干扰选项，无法形成有效选择题',
      ALREADY_PAIRED: '该概念已有配对的练习题',
      EXISTING_QUESTION: '该概念已存在练习题',
      OUT_OF_SCOPE: '超出当前课程范围',
    }
    return messages[reason] || reason
  }

  if (loading) {
    return (
      <div className="stack" role="status">
        <p>正在生成候选练习题…</p>
        <div className="progress-bar">
          <div className="progress-fill" style={{ width: '40%' }} />
        </div>
      </div>
    )
  }

  if (error && pairs.length === 0 && skipped.length === 0) {
    return (
      <div className="stack">
        <div role="alert" className="error row">
          {error}
          <button className="btn small" onClick={() => {
            setError('')
            setLoading(true)
            const ctrl = new AbortController()
            activeController.current = ctrl
            const seq = ++requestSeq.current
            fetchDrafts(remainingConceptIds, ctrl.signal, seq)
          }}>
            <RotateCcw size={15} /> 重试
          </button>
        </div>
        <button className="btn" onClick={onBack}>返回知识点列表</button>
      </div>
    )
  }

  return (
    <div className="question-preview">
      {error && (
        <div role="alert" className="error">
          {error}
        </div>
      )}

      {pairs.length === 0 && skipped.length === 0 && (
        <div className="stack">
          <p>没有可预览的练习题。</p>
          <button className="btn" onClick={onBack}>返回知识点列表</button>
        </div>
      )}

      {/* Question pairs */}
      {pairs.map(pair => (
        <div key={pair.pair_id} className="panel stack question-card">
          <header className="row spread">
            <div>
              <h3>{pair.title}</h3>
              <p className="muted">概念 ID: {pair.concept_id}</p>
            </div>
            {pair.evidence_ids.length > 0 && (
              <button
                className="btn small"
                onClick={() => open(pair.evidence_ids[0])}
              >
                <FileSearch size={16} /> 查看依据
              </button>
            )}
          </header>

          {/* Initial question */}
          <div className="question-section">
            <h4>首题</h4>
            <p className="question-prompt">{pair.initial.prompt}</p>

            <div className="choices">
              {pair.initial.choices.map(choice => (
                <div
                  key={choice.id}
                  className={`choice ${choice.id === pair.initial.answer_id ? 'correct' : ''}`}
                >
                  <span className="choice-id">{choice.id.toUpperCase()}.</span>
                  <span>{choice.text}</span>
                  {choice.id === pair.initial.answer_id && (
                    <CheckCircle2 size={16} className="check-icon" />
                  )}
                </div>
              ))}
            </div>

            {/* Answer explanation (collapsible) */}
            <button
              className="text-btn small"
              onClick={() => toggleAnswer(pair.pair_id + '-initial')}
            >
              {expandedAnswers.has(pair.pair_id + '-initial') ? (
                <>
                  <ChevronUp size={14} /> 收起答案
                </>
              ) : (
                <>
                  <ChevronDown size={14} /> 查看答案
                </>
              )}
            </button>

            {expandedAnswers.has(pair.pair_id + '-initial') && (
              <div className="answer-explanation">
                <p>{pair.initial.explanation}</p>
              </div>
            )}
          </div>

          {/* Variant question */}
          <div className="question-section">
            <h4>变式</h4>
            <p className="question-prompt">{pair.variant.prompt}</p>

            <div className="choices">
              {pair.variant.choices.map(choice => (
                <div
                  key={choice.id}
                  className={`choice ${choice.id === pair.variant.answer_id ? 'correct' : ''}`}
                >
                  <span className="choice-id">{choice.id.toUpperCase()}.</span>
                  <span>{choice.text}</span>
                  {choice.id === pair.variant.answer_id && (
                    <CheckCircle2 size={16} className="check-icon" />
                  )}
                </div>
              ))}
            </div>

            {/* Answer explanation (collapsible) */}
            <button
              className="text-btn small"
              onClick={() => toggleAnswer(pair.pair_id + '-variant')}
            >
              {expandedAnswers.has(pair.pair_id + '-variant') ? (
                <>
                  <ChevronUp size={14} /> 收起答案
                </>
              ) : (
                <>
                  <ChevronDown size={14} /> 查看答案
                </>
              )}
            </button>

            {expandedAnswers.has(pair.pair_id + '-variant') && (
              <div className="answer-explanation">
                <p>{pair.variant.explanation}</p>
              </div>
            )}
          </div>

          {/* Confirm button */}
          <div className="row question-actions">
            <button
              className="btn primary"
              disabled={saving === pair.concept_id || locked}
              onClick={() => handleConfirmPair(pair)}
            >
              {saving === pair.concept_id ? '保存中…' : '确认此练习'}
            </button>
          </div>
        </div>
      ))}

      {/* Skipped concepts */}
      {skipped.length > 0 && (
        <div className="panel stack skipped-section">
          <h3>暂无法生成的概念</h3>
          {skipped.map(item => (
            <div key={item.concept_id} className="skipped-item">
              <strong>{item.concept_id}</strong>
              <p className="muted">{renderSkipReason(item.reason)}</p>
            </div>
          ))}
        </div>
      )}

      {/* Actions */}
      <div className="row question-preview-actions">
        {pairs.length > 0 ? (
          <p className="muted">
            还剩 {pairs.length} 个概念的练习题待确认
          </p>
        ) : (
          <button className="btn primary" onClick={onComplete}>
            完成，开始复习 <ArrowRight size={16} />
          </button>
        )}
        <button className="btn" onClick={onBack}>
          返回知识点列表
        </button>
      </div>
    </div>
  )
}
