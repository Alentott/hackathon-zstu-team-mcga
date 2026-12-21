import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { RotateCcw, Search, X, BookOpen, MessagesSquare, Columns2, Scan, LockKeyhole } from 'lucide-react'
import RemoteConsent, {type Preview} from '../../components/RemoteConsent'
import { ApiError, post, type Answer } from '../../api/client'
import { AnswerEvidence } from '../evidence/EvidenceCard'
import '../evidence/evidence.css'
import EvidenceDrawing from './EvidenceDrawing'
import './ask.css'

const intents = {source:'找原文',explain:'解释',compare:'对比',scope:'课程范围'}
const tools = {source:BookOpen,explain:MessagesSquare,compare:Columns2,scope:Scan}
const hints = {
  source:'输入关键词或问题，最多 500 字',
  explain:'输入想要理解的概念，例如：什么是栈？',
  compare:'输入两个概念，例如：栈和队列有什么区别？',
  scope:'输入想核对的范围，例如：哪些内容要求掌握？'
}
const labels = {quoted:'原文摘录',derived:'条件推导',conflict:'资料冲突',insufficient:'证据不足',unavailable:'讲解暂不可用'}
const localOnlyReasons = new Set(['local_only', 'source', 'generation_disabled', 'textbook'])
// route_reason values the backend already uses to report a failed online
// attempt. UI copy stays generic; the server `notice` carries the specifics.
const remoteFailures = new Set(['timeout', 'rate_limited', 'rejected', 'unavailable', 'model_unavailable',
  'quota', 'business_error', 'protocol_error', 'empty_content', 'budget_exhausted', 'call_limit',
  'review_budget', 'reasoning_only', 'auth_error', 'forbidden', 'truncated', 'incomplete', 'model_mismatch',
  'configuration_changed'])
// Diagnosis codes that describe a malformed model response, from the shared
// contract's LectureDiagnosis enum. Anything else is a verification failure.
const formatCodes = new Set(['empty_body', 'too_long', 'json_invalid', 'duplicate_key', 'root_not_object',
  'schema_invalid', 'unsupported_status', 'claim_count_mismatch'])

/** One honest state sentence per AskResult, derived only from served fields. */
export function describeResult(data: Answer): { tone: 'ok'|'warn'|'stop'; text: string } {
  if (data.diagnosis) {
    if (formatCodes.has(data.diagnosis.reason_code)) return { tone:'warn', text:'模型返回格式异常，未采信讲解，仅保留教材原文。' }
    return { tone:'warn', text:'讲解证据核验失败，仅保留教材原文。' }
  }
  if (data.status === 'insufficient') return { tone:'stop', text:'现有资料不足以完整支持这个问题。' }
  if (data.status === 'conflict') return { tone:'stop', text:'资料中存在冲突说法，请以下方并列原文为准。' }
  if (remoteFailures.has(data.route_reason)) return { tone:'warn', text:'在线讲解未完成，仅展示教材原文。' }
  if (data.remote_preview) return { tone:'ok', text:'本地已找到原文。如需在线讲解，请确认下方将要外发的内容。' }
  if (localOnlyReasons.has(data.route_reason)) return { tone:'ok', text:'仅本地查证，未向外部模型发送任何内容。' }
  return { tone:'ok', text:`已找到 ${data.evidence.length} 条教材原文。` }
}

export function AnswerPanel({data,view}:{data:Answer,view:(id:string)=>void}) {
  const state = describeResult(data)
  return <section className="stack" aria-live="polite">
    <h3>{labels[data.status]}</h3>
    <p className={'ev-state ev-'+state.tone} role="status">{state.text}</p>
    {data.notice&&<p className="note">{data.notice}</p>}
    {data.diagnosis?.reason_code&&<p className="muted">诊断码 {data.diagnosis.reason_code}</p>}
    {data.claims.filter(c=>c.kind==='derived').map((c,i)=><div key={i}>
      {c.conditions.length>0&&<p className="muted">条件：{c.conditions.join('；')}</p>}
      <p>{c.text}</p>
      {c.evidence_ids.map(id=><button key={id} className="text-btn" onClick={()=>view(id)}>
        依据 {data.evidence.findIndex(e=>e.id===id)+1}
      </button>)}
    </div>)}
    <AnswerEvidence evidence={data.evidence} view={view}/>
    <UsageSummary data={data}/>
  </section>
}

export function UsageSummary({data}:{data:Answer}) {
  return <p className="muted ev-usage">{data.cache==='hit'?'应用缓存':data.usage.calls?'在线请求':'本地处理'} · 模型调用 {data.usage.calls} 次
    {data.usage.calls>0&&(data.usage.usage_state==='unknown'?' · 用量未知':
      ` · 输入 ${data.usage.input_total}（命中 ${data.usage.cached_input}） · 输出 ${data.usage.output_total} Token`)}</p>
}

type Failure = { kind:'network'|'stale'|'other'; message:string }

export default function Ask({path,revision,close,view}:{path:string,revision:number,close:()=>void,view:(id:string)=>void}) {
  const [question,setQuestion]=useState('')
  const [intent,setIntent]=useState<keyof typeof intents>('source')
  const [result,setResult]=useState<Answer>()
  const [preview,setPreview]=useState<Preview>()
  const [busy,setBusy]=useState(false)
  const [remote,setRemote]=useState(false)   // an approved online call is running
  const [failure,setFailure]=useState<Failure>()
  const dialog = useRef<HTMLDialogElement>(null)
  const active = useRef<AbortController | null>(null)
  const seq = useRef(0)

  // Native <dialog> traps Tab focus; the trigger is remembered here so Esc or
  // the close button returns focus exactly where the user came from.
  useLayoutEffect(() => {
    const element = dialog.current!
    const trigger = document.activeElement
    if (element.showModal) element.showModal()
    else element.open = true
    element.querySelector<HTMLElement>('.ask-intents button, textarea')?.focus({ preventScroll: true })
    return () => {
      element.close?.()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
    }
  }, [])
  useEffect(() => () => active.current?.abort(), [])
  // Leaving the course (new path or revision): drop every local result,
  // preview and approval state so nothing stale can be sent or shown.
  useEffect(() => {
    seq.current += 1
    active.current?.abort()
    active.current = null
    setResult(undefined)
    setPreview(undefined)
    setFailure(undefined)
    setBusy(false)
    setRemote(false)
  }, [path, revision])

  function clearOutcome() {
    seq.current += 1
    active.current?.abort()
    active.current = null
    setResult(undefined)
    setPreview(undefined)
    setFailure(undefined)
    setBusy(false)
    setRemote(false)
  }

  async function ask(approval?: Preview) {
    if (!question.trim()) return
    const id = ++seq.current
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    // Keep the previous result while re-running the same
    // question: only an explicit user change (clearOutcome) drops it.
    setFailure(undefined)
    setBusy(true)
    setRemote(!!approval)
    try {
      const answer = await post<Answer>(path+'/ask',{
        revision,question:question.trim(),intent,allow_remote:!!approval,consent_token:approval?.token
      },approval?.idempotency_key,controller.signal)
      if (seq.current !== id || controller.signal.aborted) return
      setResult(answer)
      setPreview(answer.remote_preview??undefined)
    } catch (e) {
      if (seq.current !== id || controller.signal.aborted) return
      if (e instanceof ApiError && e.status === 409) {
        // Material or preview version changed: keep nothing derived from it.
        clearOutcome()
        setFailure({ kind:'stale', message:e.message })
      } else if (e instanceof ApiError && e.status === 0) {
        setFailure({ kind:'network', message:e.message })
      } else {
        setFailure({ kind:'other', message:(e as Error).message })
      }
    } finally {
      if (seq.current === id) {
        active.current = null
        setBusy(false)
        setRemote(false)
      }
    }
  }

  return <dialog ref={dialog} className="ask-drawer ask-console" aria-label="查找证据"
    onCancel={event => { event.preventDefault(); close() }}
    onKeyDown={event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        close()
      }
    }}
    onClick={event => { if (event.target === event.currentTarget) close() }}>
    <div className={result||failure?"ask-shell has-results":"ask-shell"}>
      <header className="ask-head">
        <div>
          <div className="ask-code" aria-hidden="true"><span className="slashes"/> FIG. 03　/　EVIDENCE</div>
          <h2>查找证据</h2>
        </div>
        <EvidenceDrawing/>
        <button className="icon" onClick={close} aria-label="关闭"><X size={21}/></button>
      </header>
      <div className="ask-body stack">
      <div className="ask-intents" role="group" aria-label="查证意图">
        {(Object.keys(intents) as Array<keyof typeof intents>).map(i=>{
          const Icon=tools[i]
          return <button key={i} className="btn small" aria-pressed={i===intent}
            onClick={()=>{setIntent(i);clearOutcome()}}><Icon size={18} aria-hidden="true"/>{intents[i]}</button>
        })}
      </div>
      <div className="ask-input">
        <textarea maxLength={500} aria-label="问题" placeholder={hints[intent]} value={question}
          onChange={e=>{setQuestion(e.target.value);clearOutcome()}}/>
        <span aria-hidden="true">{question.length} / 500</span>
      </div>
      <div className="ask-actions">
        <p><LockKeyhole size={15} aria-hidden="true"/>先查本地资料，在线讲解需逐次确认。</p>
        <button className="btn primary" disabled={busy||!question.trim()} onClick={()=>ask()}>
          <Search size={18}/>{busy&&!remote?'查找中…':'本地查证'}</button>
      </div>
      {busy&&remote&&<p className="ev-state ev-warn" role="status">正在在线讲解，仅使用本次已确认的片段…</p>}
      {failure&&<div role="alert" className="ev-fail panel stack">
        <p className="error">{failure.kind==='network'?'网络连接失败：'
          :failure.kind==='stale'?'资料版本发生变化：':'查证失败：'}{failure.message}</p>
        {failure.kind==='stale'&&<p className="muted">旧的在线讲解预览与授权已清除，请重新本地查证。</p>}
        {failure.kind!=='stale'&&result&&<p className="muted">下方保留上次查证结果，本次未能核对最新版本。</p>}
        <button className="btn small" onClick={()=>ask()}><RotateCcw size={15}/>重新本地查证</button>
      </div>}
      {result&&<AnswerPanel data={result} view={view}/>}
      {preview&&!failure&&<RemoteConsent preview={preview} subject={question.trim()} purpose="讲解" busy={busy}
        approve={()=>ask(preview)} cancel={()=>{setPreview(undefined)}}/>}
      </div>
    </div>
  </dialog>
}
