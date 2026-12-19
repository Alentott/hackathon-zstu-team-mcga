import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, CheckCircle2, RotateCcw, X } from 'lucide-react'
import { useMaterials } from './materials'
import { discover } from './discovery'
import type { DiscoverResponse } from './types'
import CandidateList from './CandidateList'
import QuestionPreview from './QuestionPreview'
import './learning-setup.css'

interface Props {
  sourceId: string
  role: 'textbook' | 'slides' | 'exercise'
  revision: number
  deduplicated: boolean
  onClose: () => void
}

type Step = 'discover' | 'confirm' | 'preview' | 'done'

export default function LearningSetup({ sourceId, role, revision, deduplicated, onClose }: Props) {
  const { base, course, map, locked, refresh, saved } = useMaterials()
  const [step, setStep] = useState<Step>(deduplicated ? 'done' : 'discover')
  const [discoverData, setDiscoverData] = useState<DiscoverResponse>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(!deduplicated)
  const [loadingMore, setLoadingMore] = useState(false)
  const [moreError, setMoreError] = useState('')

  // Monotonic request sequence to prevent stale writes
  const requestSeq = useRef(0)
  const activeController = useRef<AbortController | null>(null)

  // Cleanup on unmount
  useEffect(() => {
    return () => activeController.current?.abort()
  }, [])

  // Initial discovery
  useEffect(() => {
    if (deduplicated || step !== 'discover') return

    const controller = new AbortController()
    activeController.current = controller
    const seq = ++requestSeq.current

    setLoading(true)
    setError('')

    discover(course.id, { revision, source_id: sourceId }, controller.signal)
      .then(data => {
        if (controller.signal.aborted || seq !== requestSeq.current) return
        setDiscoverData(data)
        setMoreError('')
        setLoading(false)
      })
      .catch(reason => {
        if (controller.signal.aborted || seq !== requestSeq.current) return
        const msg = reason instanceof Error ? reason.message : '无法读取教材内容，请重试。'
        setError(msg)
        setLoading(false)
      })

    return () => controller.abort()
  }, [course.id, revision, sourceId, deduplicated, step])

  // Load the next truncated page (backend caps each response at 100 candidates).
  const loadedCount = discoverData?.candidates.length ?? 0
  const remaining = discoverData ? Math.max(discoverData.total - loadedCount, 0) : 0
  const loadMore = () => {
    if (!discoverData || loadingMore) return

    const controller = new AbortController()
    activeController.current = controller
    const seq = ++requestSeq.current

    setLoadingMore(true)
    setMoreError('')

    discover(course.id, {
      revision: discoverData.revision,
      source_id: discoverData.source_id,
      offset: loadedCount,
    }, controller.signal)
      .then(data => {
        if (controller.signal.aborted || seq !== requestSeq.current) return
        setDiscoverData(prev => {
          if (!prev) return data
          // Dedupe by candidate_id; keep first occurrence and prior order.
          const seen = new Set(prev.candidates.map(c => c.candidate_id))
          const merged = [...prev.candidates]
          for (const candidate of data.candidates) {
            if (!seen.has(candidate.candidate_id)) {
              seen.add(candidate.candidate_id)
              merged.push(candidate)
            }
          }
          const sections = [...prev.sections]
          const known = new Set(sections.map(s => JSON.stringify(s.path)))
          for (const section of data.sections) {
            if (!known.has(JSON.stringify(section.path))) sections.push(section)
          }
          return { ...data, candidates: merged, sections, total: data.total }
        })
        setLoadingMore(false)
      })
      .catch(reason => {
        if (controller.signal.aborted || seq !== requestSeq.current) return
        // Keep the already-loaded page usable; report the failure inline.
        setMoreError(reason instanceof Error ? reason.message : '无法加载剩余候选，请重试。')
        setLoadingMore(false)
      })
  }

  // Handle successful concept confirmation
  const handleConceptsConfirmed = (newRevision: number, mapping: Array<{ candidate_id: string; concept_id: string }>) => {
    // Update local state with new revision
    refresh()
    setDiscoverData(prev => prev ? { ...prev, revision: newRevision } : undefined)
    setStep('preview')
  }

  // Handle completion - ready to start studying
  const handleComplete = () => {
    setStep('done')
    saved('知识点和练习已准备就绪，可以开始复习。')
    onClose()
  }

  // Retry discovery
  const handleRetry = () => {
    setError('')
    setMoreError('')
    setDiscoverData(undefined)
    setStep('discover')
  }

  // Cancel and close
  const handleCancel = () => {
    activeController.current?.abort()
    onClose()
  }

  if (deduplicated) {
    return (
      <div className="panel stack learning-setup" role="dialog" aria-label="学习引导">
        <header className="row spread">
          <h2>资料已存在</h2>
          <button className="btn small" onClick={handleCancel} aria-label="关闭">
            <X size={18} />
          </button>
        </header>
        <p>这份教材之前已经导入过，无需重复发现知识点。</p>
        <div className="row">
          <button className="btn primary" onClick={handleCancel}>
            返回资料页 <ArrowRight size={16} />
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="panel stack learning-setup" role="dialog" aria-label="学习引导">
      <header className="row spread">
        <div>
          <div className="eyebrow">学习引导 · 步骤 {step === 'discover' ? '1' : step === 'confirm' ? '2' : step === 'preview' ? '3' : '完成'}/3</div>
          <h2>
            {step === 'discover' && '正在分析教材'}
            {step === 'confirm' && '确认知识点'}
            {step === 'preview' && '预览练习题'}
            {step === 'done' && '准备就绪'}
          </h2>
        </div>
        <button className="btn small" onClick={handleCancel} aria-label="关闭引导">
          <X size={18} />
        </button>
      </header>

      {error && (
        <div role="alert" className="error row">
          {error}
          <button className="btn small" onClick={handleRetry}>
            <RotateCcw size={15} /> 重试
          </button>
        </div>
      )}

      {loading && step === 'discover' && (
        <div className="stack" role="status">
          <p>正在从教材中提取定义块和知识点…</p>
          <div className="progress-bar">
            <div className="progress-fill" style={{ width: '60%' }} />
          </div>
          <p className="muted">这可能需要几分钟，取决于教材大小。</p>
          <button className="btn" onClick={handleCancel}>取消</button>
        </div>
      )}

      {!loading && !error && step === 'discover' && discoverData && (
        <>
          <div className="row">
            <BookOpen size={20} />
            <div>
              <strong>{discoverData.source_id}</strong>
              <p className="muted">共 {discoverData.total} 个候选知识点，{discoverData.sections.length} 个章节</p>
            </div>
          </div>

          {discoverData.truncated && remaining > 0 && (
            <div className="note row spread">
              <span>结果已截断：每次最多返回 100 个候选，已加载 {loadedCount} / {discoverData.total}。</span>
              <button className="btn small" onClick={loadMore} disabled={loadingMore}>
                {loadingMore ? '加载中…' : `加载剩余 ${remaining} 个候选`}
              </button>
            </div>
          )}
          {moreError && (
            <div role="alert" className="error row">
              {moreError}
              <button className="btn small" onClick={loadMore} disabled={loadingMore}>
                <RotateCcw size={15} /> 重试加载
              </button>
            </div>
          )}

          <CandidateList
            data={discoverData}
            onConfirm={handleConceptsConfirmed}
            onCancel={handleCancel}
          />
        </>
      )}

      {step === 'preview' && discoverData && (
        <QuestionPreview
          cid={course.id}
          revision={discoverData.revision}
          onComplete={handleComplete}
          onBack={() => setStep('confirm')}
        />
      )}

      {step === 'done' && (
        <div className="stack">
          <CheckCircle2 size={48} className="success-icon" />
          <h3>已完成知识点确认</h3>
          <p>现在可以从知识地图中选择要复习的内容了。</p>
          <button className="btn primary" onClick={handleCancel}>
            前往知识地图 <ArrowRight size={16} />
          </button>
        </div>
      )}
    </div>
  )
}
