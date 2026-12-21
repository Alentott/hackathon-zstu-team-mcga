import SendPreview from './SendPreview'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, download, post, type Course } from '../../api/client'
import EvidenceDrawer from '../evidence/EvidenceDrawer'
import CanvasAdapter from './canvas/CanvasAdapter'
import { ancestorIds, defaultCollapsed, searchNodes } from './canvas/toMindData'
import OutlineView from './OutlineView'
import {
  STAGE_LABEL, STATUS_LABEL, type JobView, type MapSnapshot, type PreviewView,
  type SamplePayload, type SourceItem,
} from './types'
import './mindmap.css'

const roles = { textbook: '教材', slides: '课件', exercise: '作业' }
const stages = ['阅读资料', '整理分支', '核对引文', '独立复核', '保存']

export default function MindMapPage({ course, onAsk }: {
  course: Course
  onAsk: (question: string, context: string) => void
}) {
  const base = `/courses/${encodeURIComponent(course.id)}`
  const [sources, setSources] = useState<SourceItem[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [ranges, setRanges] = useState<Record<string, { from: number, to: number }>>({})
  const [mode, setMode] = useState<'strict' | 'tutor'>('strict')
  const [detail, setDetail] = useState<'brief' | 'standard'>('standard')
  const [snapshot, setSnapshot] = useState<MapSnapshot>()
  const [sample, setSample] = useState<SamplePayload>()
  const [selected, setSelected] = useState<string>()
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [list, setList] = useState(false)
  const [diff, setDiff] = useState('')
  const [hidden, setHidden] = useState(false)
  const [query, setQuery] = useState('')
  const [job, setJob] = useState<JobView>()
  const [preview, setPreview] = useState<PreviewView>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [evidence, setEvidence] = useState<string>()
  const seq = useRef(0)
  const abort = useRef<AbortController | undefined>(undefined)

  useEffect(() => {
    setPreview(undefined)
    setJob(undefined)
    setBusy('')
    const ctrl = new AbortController()
    api<{ items: SourceItem[] }>(`${base}/sources`, { signal: ctrl.signal })
      .then(data => {
        if (ctrl.signal.aborted) return
        setSources(data.items)
        setPicked(data.items.map(item => item.id))
        setRanges(Object.fromEntries(data.items.map(item => [item.id, { from: 1, to: item.page_count }])))
      })
      .catch(reason => { if (!ctrl.signal.aborted) setError(reason.message) })
    api<{ items: { snapshot_id: string, stale: boolean }[] }>(`${base}/mindmaps/snapshots`, { signal: ctrl.signal })
      .then(async data => {
        const latest = data.items.find(item => !item.stale) ?? data.items[0]
        if (!latest || ctrl.signal.aborted) return
        const snap = await api<MapSnapshot>(`${base}/mindmaps/snapshots/${latest.snapshot_id}`, { signal: ctrl.signal })
        if (!ctrl.signal.aborted) {
          setSnapshot(snap)
          setSelected(snap.root_id)
          setCollapsed(defaultCollapsed(snap))
        }
      })
      .catch(() => undefined)
    const saved = sessionStorage.getItem(`mm-job-${course.id}`)
    if (saved) {
      api<JobView>(`${base}/mindmaps/jobs/${saved}`, { signal: ctrl.signal })
        .then(state => {
          if (ctrl.signal.aborted) return
          setJob(state)
          if (state.state === 'awaiting_preview' || state.state === 'awaiting_consent') {
            void showPreview(state, seq.current).catch(reason => { if (!ctrl.signal.aborted) setError(reason.message) })
          } else if (state.state === 'queued' || state.state === 'running') {
            void poll(state.job_id, seq.current)
          }
        })
        .catch(() => sessionStorage.removeItem(`mm-job-${course.id}`))
    }
    return () => { seq.current++; ctrl.abort() }
  }, [base, course.id, course.revision])

  useEffect(() => () => abort.current?.abort(), [])

  const node = snapshot?.nodes.find(item => item.id === selected)
  const hits = useMemo(() => snapshot ? searchNodes(snapshot, query) : [], [snapshot, query])

  async function openSample() {
    setError('')
    const data = await api<SamplePayload>('/mindmaps/sample')
    setSample(data)
    setSnapshot(data.snapshot)
    setCollapsed(defaultCollapsed(data.snapshot))
    setSelected(data.snapshot.nodes.find(item => item.title === '平均速度')?.id ?? data.snapshot.root_id)
  }

  function reveal(id: string) {
    setSelected(id)
    if (!snapshot) return
    setCollapsed(current => {
      const next = new Set(current)
      for (const parent of ancestorIds(snapshot, id)) next.delete(parent)
      return next
    })
  }

  async function poll(jobId: string, ticket: number) {
    for (let i = 0; i < 80; i++) {
      if (ticket !== seq.current) return
      const state = await api<JobView>(`${base}/mindmaps/jobs/${jobId}`)
      if (ticket !== seq.current) return
      setJob(state)
      if (state.state === 'completed' && state.snapshot_id) {
        const snap = await api<MapSnapshot>(`${base}/mindmaps/snapshots/${state.snapshot_id}`)
        if (ticket !== seq.current) return
        setSample(undefined)
        setSnapshot(previous => {
          if (previous && state.snapshot_id) {
            const before = new Set(previous.nodes.map(item => item.title))
            const after = new Set(snap.nodes.map(item => item.title))
            const added = [...after].filter(title => !before.has(title)).length
            const removed = [...before].filter(title => !after.has(title)).length
            setDiff(`新版本已保存。相对上一份：新增 ${added} 个标题，去掉 ${removed} 个标题。旧版仍可在快照列表中保留。`)
          }
          return snap
        })
        setSelected(snap.root_id)
        setCollapsed(defaultCollapsed(snap))
        setPreview(undefined)
        setBusy('')
        sessionStorage.removeItem(`mm-job-${course.id}`)
        return
      }
      if (['failed', 'cancelled', 'interrupted', 'stale'].includes(state.state)) {
        setBusy('')
        setError(state.error_code ? `生成未完成：${state.error_code}` : '生成未完成，已保留上一份有效导图。')
        return
      }
      if (state.state === 'awaiting_preview' || state.state === 'awaiting_consent') {
        setBusy('')
        if (state.next_action) await showPreview(state, ticket)
        return
      }
      await new Promise(resolve => setTimeout(resolve, 400))
    }
    setBusy('')
    setError('等待超时。任务仍可稍后刷新查看，没有自动重试。')
  }

  async function showPreview(state: JobView, ticket: number) {
    if (!state.next_action) return
    const body = await post<PreviewView>(`${base}/mindmaps/jobs/${state.job_id}/preview`, {
      revision: course.revision, step_id: state.next_action.step_id,
    })
    if (ticket !== seq.current) return
    if (body.job_id !== state.job_id || body.step_id !== state.next_action.step_id ||
        body.stage !== state.next_action.stage) throw new Error('预览与任务不匹配，请重新预览')
    setPreview(body)
    setJob(state)
  }

  async function start(branchId?: string) {
    setError('')
    setDiff('')
    const chosen = sources.filter(item => picked.includes(item.id))
    if (!chosen.length) {
      setError('请至少选择一份资料，或先查看自编示例。')
      return
    }
    const ticket = ++seq.current
    abort.current?.abort()
    abort.current = new AbortController()
    setPreview(undefined)
    setBusy('正在建立任务')
    try {
      const created = await post<JobView>(`${base}/mindmaps/jobs`, {
        revision: course.revision, mode, detail,
        sources: chosen.map(item => {
          const range = ranges[item.id] ?? { from: 1, to: item.page_count }
          return {
            source_id: item.id, version: item.version,
            from_ordinal: Math.max(1, range.from), to_ordinal: Math.min(item.page_count, range.to),
          }
        }),
        base_snapshot_id: branchId ? snapshot?.snapshot_id : undefined,
        branch_id: branchId,
      })
      if (ticket !== seq.current) return
      setJob(created)
      sessionStorage.setItem(`mm-job-${course.id}`, created.job_id)
      await showPreview(created, ticket)
      setBusy('')
    } catch (reason) {
      if (ticket !== seq.current) return
      setBusy('')
      setError((reason as Error).message)
    }
  }

  async function approve() {
    if (!job || !preview || preview.job_id !== job.job_id || job.revision !== course.revision) return
    const ticket = seq.current
    setBusy(STAGE_LABEL[preview.stage] || '正在生成')
    setPreview(undefined)
    try {
      await post(`${base}/mindmaps/jobs/${job.job_id}/execute`, {
        revision: course.revision, step_id: preview.step_id, consent_token: preview.consent_token,
      }, preview.idempotency_key)
      await poll(job.job_id, ticket)
    } catch (reason) {
      setBusy('')
      setError((reason as Error).message)
    }
  }

  function refreshPreview() {
    if (!job) return
    setError('')
    setPreview(undefined)
    const ticket = ++seq.current
    void showPreview(job, ticket).catch(reason => {
      if (ticket === seq.current) setError(reason.message)
    })
  }

  async function cancel() {
    if (!job) return
    ++seq.current
    setPreview(undefined)
    await post(`${base}/mindmaps/jobs/${job.job_id}/cancel`, { revision: course.revision })
    setPreview(undefined)
    setBusy('')
    setJob(undefined)
    sessionStorage.removeItem(`mm-job-${course.id}`)
  }

  async function exportMap(format: 'json' | 'markdown') {
    if (sample && snapshot) {
      const blob = new Blob([JSON.stringify(snapshot, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = '自编示例.json'
      link.click()
      URL.revokeObjectURL(url)
      return
    }
    if (!snapshot?.snapshot_id) return
    const file = await download(`${base}/mindmaps/snapshots/${snapshot.snapshot_id}/export?format=${format}`)
    const url = URL.createObjectURL(file.blob)
    const link = document.createElement('a')
    link.href = url
    link.download = file.filename
    link.click()
    URL.revokeObjectURL(url)
  }

  const sampleQuote = sample && node?.refs[0]
    ? sample.pages.find(page => page.ordinal === node.refs[0].ordinal)?.text
    : ''

  return (
    <section className="mm-page">
      <header className="mm-head">
        <div>
          <div className="mm-kicker">FIG. 04 / MIND MAP</div>
          <h1>{snapshot?.nodes.find(item => item.id === snapshot.root_id)?.title || course.title}</h1>
          <p className="muted">{sources.map(item => roles[item.role]).join(' + ') || '尚未导入资料'} / {mode === 'strict' ? '严谨模式' : '智能辅导'}</p>
        </div>
        <div className="row">
          <button className="btn" disabled={!snapshot} onClick={() => exportMap(sample ? 'json' : 'markdown')}>导出 ↓</button>
          {snapshot?.snapshot_id && <button className="btn" onClick={() => exportMap('json')}>导出 JSON</button>}
          <button className="btn primary" onClick={() => start()}>选择资料并生成 →</button>
        </div>
      </header>

      {!snapshot && (
        <section className="panel mm-empty stack">
          <p>可以从一份教材、课件或作业开始。没有凭据时也能查看自编示例。</p>
          <div className="row" style={{ justifyContent: 'center' }}>
            <button className="btn" onClick={openSample}>查看示例</button>
          </div>
        </section>
      )}

      {sources.length > 0 && (
        <section className="panel mm-scope">
          <div className="row">
            {sources.map(item => (
              <label key={item.id} className="row">
                <input type="checkbox" checked={picked.includes(item.id)}
                  onChange={event => setPicked(current => event.target.checked ? [...current, item.id] : current.filter(id => id !== item.id))} />
                {roles[item.role]} · {item.name} · {item.page_count} 页
                <input type="number" min={1} max={item.page_count} aria-label={`${item.name} 起始页`}
                  value={ranges[item.id]?.from ?? 1}
                  onChange={event => setRanges(current => ({ ...current, [item.id]: { from: Number(event.target.value) || 1, to: current[item.id]?.to ?? item.page_count } }))} />
                <span>至</span>
                <input type="number" min={1} max={item.page_count} aria-label={`${item.name} 结束页`}
                  value={ranges[item.id]?.to ?? item.page_count}
                  onChange={event => setRanges(current => ({ ...current, [item.id]: { from: current[item.id]?.from ?? 1, to: Number(event.target.value) || item.page_count } }))} />
              </label>
            ))}
          </div>
          <div className="row">
            <label>模式
              <select value={mode} onChange={event => setMode(event.target.value as typeof mode)}>
                <option value="strict">严谨</option>
                <option value="tutor">智能辅导</option>
              </select>
            </label>
            <label>详略
              <select value={detail} onChange={event => setDetail(event.target.value as typeof detail)}>
                <option value="brief">简要</option>
                <option value="standard">标准</option>
              </select>
            </label>
            <button className="btn small" onClick={openSample}>查看示例</button>
          </div>
        </section>
      )}

      {preview && <SendPreview key={preview.idempotency_key} preview={preview}
        approve={approve} reject={() => { void cancel().catch(reason => setError(reason.message)) }}
        refresh={refreshPreview} />}
      {!preview && !busy && job?.next_action && <button className="btn" onClick={refreshPreview}>重新预览</button>}
      {busy && <p role="status">{busy} · {stages.join(' → ')}</p>}
      {job && <p className="muted">任务 {job.state} · {job.progress.done}/{job.progress.total} · 已调用 {job.usage.calls} 次</p>}
      {job && !preview && (
        <p className="note">已选定 {sources.filter(item => picked.includes(item.id)).map(item => `${roles[item.role]} 第 ${ranges[item.id]?.from ?? 1}–${ranges[item.id]?.to ?? item.page_count} 页`).join('，') || '资料'}。未确认不会请求模型。</p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {diff && <p className="note">{diff}</p>}
      {sample && <p className="note">自编示例 · 与课程数据隔离，不代表真实生成结果。</p>}
      {snapshot?.stale && <p className="note">资料已换版，这张旧图不能作为当前学习依据。</p>}

      {snapshot && (
        <>
          <div className="row spread">
            <div className="row">
              <button className="btn small" aria-pressed={!list} onClick={() => setList(false)}>导图</button>
              <button className="btn small" aria-pressed={list} onClick={() => setList(true)}>清单</button>
            </div>
            <label>搜索节点
              <input value={query} onChange={event => setQuery(event.target.value)} placeholder="定位离屏节点" />
            </label>
          </div>
          {hits.length > 0 && <div className="row">{hits.map(item =>
            <button key={item.id} className="btn small" onClick={() => reveal(item.id)}>{item.title}</button>)}</div>}
          <div className="mm-body">
            {list
              ? <OutlineView snapshot={snapshot} selectedId={selected} onSelect={reveal} />
              : <CanvasAdapter snapshot={snapshot} selectedId={selected} collapsedIds={collapsed} onSelect={reveal}
                  onToggle={id => setCollapsed(current => {
                    const next = new Set(current)
                    if (next.has(id)) next.delete(id)
                    else next.add(id)
                    return next
                  })} />}
            <aside className="mm-side">
              <div className="mm-kicker">NODE {node ? STATUS_LABEL[node.status] : ''}</div>
              <h2>{node?.title || '选择一个节点'}</h2>
              {node && node.kind !== 'group' && (
                hidden
                  ? <button className="btn" onClick={() => setHidden(false)}>显示解释</button>
                  : <p>{node.summary}</p>
              )}
              {node?.kind !== 'group' && !hidden && <button className="text-btn" onClick={() => setHidden(true)}>遮盖解释</button>}
              {node?.refs[0] && (
                <div className="mm-quote">
                  <p className="muted">原文依据</p>
                  <p>{node.refs[0].quote}</p>
                  {sample
                    ? <p className="muted">{sampleQuote}</p>
                    : <button className="text-btn" onClick={() => setEvidence(node.refs[0].span_id)}>查看原页 ↗</button>}
                </div>
              )}
              {node && node.kind !== 'group' && (
                <button className="btn primary" onClick={() => onAsk(`请根据原文解释「${node.title}」`, node.refs[0]?.quote || node.summary)}>
                  带到 AI 对话 →
                </button>
              )}
              {node && snapshot.snapshot_id && node.kind === 'group' && node.id !== snapshot.root_id && (
                <button className="btn" onClick={() => start(node.id)}>重生成这一支</button>
              )}
            </aside>
          </div>
          <div className="mm-legend">
            <span>● 原文</span><span>○ 待核</span><span>斜纹 冲突</span><span>◇ AI 补充</span>
            <span className="muted">实线表示树形归属，不表达因果。</span>
          </div>
        </>
      )}
      {evidence && <EvidenceDrawer cid={course.id} id={evidence} onClose={() => setEvidence(undefined)} />}
    </section>
  )
}
