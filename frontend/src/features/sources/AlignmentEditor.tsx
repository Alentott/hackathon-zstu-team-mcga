import { useState } from 'react'
import { Check, Link2, X } from 'lucide-react'
import type { Evidence } from '../../api/client'
import RemoteConsent, { type Preview } from '../../components/RemoteConsent'
import { citation } from '../evidence/QuotePanel'
import EvidenceSearch from './EvidenceSearch'
import { type Alignment, type Concept, type Role, useCommand, useMaterials } from './materials'

type Candidate = Alignment['candidates'][number]
const kinds = { textbook: 'definition', slides: 'scope', exercise: 'practice' } as const
const descriptions = { definition: '教材定义', scope: '课件范围', practice: '作业练习' }
const tags = {
  required: '要求掌握', understand: '理解即可', excluded: '不在范围',
  included: '纳入范围', optional: '选学', unknown: '范围不明',
}

export default function AlignmentEditor() {
  const { locked, map, open, saved } = useMaterials()
  const [section, setSection] = useState('')
  const [candidates, setCandidates] = useState<Candidate[]>()
  const [match, setMatch] = useState<Alignment>()
  const [manual, setManual] = useState(false)
  const [selected, setSelected] = useState<Evidence[]>([])
  const [scopes, setScopes] = useState<Record<string, string>>({})
  const [title, setTitle] = useState('')
  const [aliases, setAliases] = useState('')
  const { send, error, setError, pending } = useCommand()

  async function align(approval?: Preview) {
    const result = await send<Alignment>('/align', {
      revision: map.revision, section: section.trim(), allow_remote: !!approval,
      consent_token: approval?.token,
    }, 'POST', approval?.idempotency_key)
    if (result) {
      setMatch(result)
      setCandidates(result.candidates)
      setManual(!result.candidates.length)
    }
  }

  function remove(candidate: Candidate) {
    setMatch(undefined)
    setCandidates(current => current?.filter(item => item !== candidate))
  }

  async function confirm(candidate?: Candidate) {
    const label = candidate?.title ?? title.trim()
    if (!label) return setError('请输入概念名称。')
    if (!candidate && !selected.length) return setError('请先查找并勾选至少一处原文。')
    const links = candidate?.links ?? selected.map(item => ({
      span_id: item.id,
      kind: kinds[item.role as Role],
      scope_tag: item.role === 'slides' ? scopes[item.id] || null : null,
    }))
    const result = await send<Concept>('/concepts', {
      revision: map.revision,
      title: label,
      aliases: candidate ? [] : [...new Set(aliases.split(/[,，、\n]/).map(alias => alias.trim()).filter(Boolean))],
      links,
    })
    if (!result) return
    if (candidate) remove(candidate)
    else {
      setSelected([])
      setScopes({})
      setTitle('')
      setAliases('')
    }
    saved(`已确认「${label}」的关联，可在知识地图中核对。`)
  }

  function toggle(item: Evidence) {
    setSelected(current => current.some(entry => entry.id === item.id)
      ? current.filter(entry => entry.id !== item.id)
      : [...current, item])
  }

  return (
    <div className="stack">
      <form className="src-align" onSubmit={event => { event.preventDefault(); void align() }}>
        <label>章节或主题
          <input value={section} placeholder="输入章节名或关键词" disabled={pending}
            onChange={event => { setSection(event.target.value); setCandidates(undefined); setMatch(undefined) }} />
        </label>
        <button className="btn dark" disabled={pending || locked || !section.trim()}><Link2 size={16} />查找候选</button>
        <button type="button" className="btn" aria-expanded={manual} disabled={pending}
          onClick={() => setManual(!manual)}>{manual ? '收起手工关联' : '手工关联'}</button>
      </form>
      <div className="muted">先在本地匹配。仅在明确同意后外发片段，核对依据后逐条接受或移除。</div>
      {match?.notice&&<p className="note" role="status">{match.notice} · 调用 {match.usage.calls} 次</p>}
      {match?.remote_preview&&match.revision===map.revision&&
        <RemoteConsent preview={match.remote_preview} subject={section.trim()} purpose="匹配" busy={pending||locked}
          approve={()=>align(match.remote_preview!)} cancel={()=>setMatch(undefined)}/>}
      {pending && <div role="status">正在处理关联…</div>}
      {candidates?.length === 0 && <div role="status">暂无待确认的候选，可手工查词建立关联。</div>}
      {candidates?.map((item, index) => (
        <article className="src-result stack" key={`${item.title}-${index}`}>
          <h3>{item.title} {item.origin==='model'&&<span className="tag">模型候选 · 待确认</span>}</h3>
          <div className="row">
            {item.links.map((link, i) => (
              <button key={link.span_id + i} className="btn small" onClick={() => open(link.span_id)}>
                核对{descriptions[link.kind as keyof typeof descriptions]}
                {link.scope_tag && ` · ${tags[link.scope_tag as keyof typeof tags]}`}
              </button>
            ))}
          </div>
          <div className="row">
            <button className="btn small primary" disabled={pending || locked || !item.links.length} onClick={() => void confirm(item)}>
              <Check size={16} />接受关联
            </button>
            <button className="btn small" disabled={pending} onClick={() => remove(item)}>移除</button>
          </div>
        </article>
      ))}
      {manual && (
        <section className="src-manual stack">
          <h3>手工关联</h3>
          <EvidenceSearch selection={{ selected, toggle }} />
          <div className="eyebrow">已选依据 / {selected.length}</div>
          {selected.map(item => (
            <div className="row" key={item.id}>
              <button className="btn small" onClick={() => open(item.id)}>{citation(item)}</button>
              {item.role === 'slides' && (
                <select aria-label="课件范围" value={scopes[item.id] ?? ''} disabled={pending}
                  onChange={event => setScopes({ ...scopes, [item.id]: event.target.value })}>
                  <option value="">未标注范围</option>
                  {Object.entries(tags).map(([tag, text]) => <option value={tag} key={tag}>{text}</option>)}
                </select>
              )}
              <button className="btn small" disabled={pending} onClick={() => toggle(item)}><X size={14} />移除</button>
            </div>
          ))}
          <form className="src-align" onSubmit={event => { event.preventDefault(); void confirm() }}>
            <label>概念名称<input required value={title} disabled={pending} onChange={event => setTitle(event.target.value)} /></label>
            <label>别名（可选）<input placeholder="用逗号分隔" value={aliases} disabled={pending}
              onChange={event => setAliases(event.target.value)} /></label>
            <button className="btn primary" disabled={pending || locked}>确认手工关联</button>
          </form>
        </section>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  )
}
