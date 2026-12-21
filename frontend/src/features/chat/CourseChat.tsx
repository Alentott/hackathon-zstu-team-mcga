import { useEffect, useRef, useState } from 'react'
import { ArrowUp, BookOpen, MessageCircle, Settings2, Sparkles, X } from 'lucide-react'
import { ApiError, post } from '../../api/client'
import type { components } from '../../api/schema'
import EvidenceDrawer from '../evidence/EvidenceDrawer'
import './chat.css'

type Request = components['schemas']['ChatInput']
type Result = components['schemas']['ChatResult']
type Turn = {body: Request, data: Result}
type Props = {cid:string, title:string, revision:number, available:boolean, settings:()=>void, refresh:()=>void, draft?:{question:string, context:string, nonce:number}}
function resultTitle(notice:string) {
  if (notice.includes('不足以回答')) return '已结束 · 资料依据不足'
  if (notice.includes('输出长度上限')) return '已结束 · 回答被截断'
  return '本次未生成回答'
}
function sources(data:Result, open:(id:string)=>void) {
  const cards=data.evidence.map(e=><button key={e.id} className="chat-source" onClick={()=>open(e.id)}>
    <b><BookOpen size={14}/> {roles[e.role]} · {e.name} {e.pdf_page?'· PDF '+e.pdf_page:''} ↗</b>
    {e.quote}</button>)
  if (!data.usage.calls || !cards.length) return cards
  return <details className="chat-citations"><summary>查看本次原文 · {cards.length} 条</summary>{cards}</details>
}
const modes = {strict:'严谨模式', tutor:'智能辅导'} as const
function hasReply(data:Result) {return Boolean(data.answer || data.supplement)}
const roles = {textbook:'教材',slides:'课件',exercise:'作业'}

export default function CourseChat({cid,title,revision,available,settings,refresh,draft}:Props) {
  const drawer = useRef<HTMLDialogElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const last = useRef<HTMLElement>(null)
  const active = useRef<AbortController | null>(null)
  const [history,setHistory] = useState<Turn[]>([])
  const [question,setQuestion] = useState('')
  const [role,setRole] = useState<Request['role']>(null)
  const [mode,setMode] = useState<Request['mode']>('strict')
  const [follow,setFollow] = useState(true)
  const [error,setError] = useState('')
  const [busy,setBusy] = useState('')
  const [seconds,setSeconds] = useState(0)
  const [quote,setQuote] = useState('')
  const latest = history.at(-1)
  const previous = history.filter(t=>hasReply(t.data) && t.body.role===role && t.body.mode===mode).at(-1)
  useEffect(()=>()=>active.current?.abort(),[])
  useEffect(()=>{
    if(!draft) return
    setQuestion(draft.question)
    drawer.current?.showModal()
    input.current?.focus()
  },[draft])
  useEffect(()=>{last.current?.scrollIntoView?.({block:'start'})},[history.length,busy])
  function clear() {
    active.current?.abort()
    active.current=null
    setBusy(''); setHistory([]); setQuestion(''); setError(''); setQuote('')
    input.current?.focus()
  }
  function decline() {
    setHistory(h=>h.map(t=>t.data.preview ? {...t,data:{...t.data,preview:null,notice:'只保留本地原文，未发送。'}}:t))
  }
  function switchMode(next:Request['mode']) {
    if(active.current || next===mode) return
    if(latest?.data.preview) {
      setQuestion(latest.body.question)
      decline()
    }
    setError('')
    setMode(next)
    input.current?.focus()
  }
  function stopWaiting(message:string) {
    const ctrl=active.current
    if(!ctrl) return
    ctrl.abort()
    active.current=null
    if(latest?.data.preview && busy==='在线') {
      setQuestion(latest.body.question)
      setHistory(h=>h.map(t=>t.data.preview?{...t,data:{...t.data,preview:null,notice:'已停止等待，原文仍可查看。'}}:t))
    }
    setBusy('')
    setError(message)
  }
  useEffect(()=>{
    if(!busy) return
    const start=Date.now()
    const timer=window.setInterval(()=>{
      const elapsed=Math.floor((Date.now()-start)/1000)
      setSeconds(elapsed)
      if(elapsed >= (busy==='在线'?130:20)) {
        stopWaiting(busy==='在线'?'等待超时，已发出的请求可能仍在处理。没有自动重试。':'本地查找超时，请检查应用服务。')
      }
    },1000)
    return ()=>window.clearInterval(timer)
  },[busy])
  async function send(approve=false) {
    if (active.current) return
    const preview = approve && latest?.data.preview
    if (approve && !preview) return
    const context = follow && previous
      ? Array.from([previous.body.question,previous.data.answer,previous.data.supplement].filter(Boolean).join('\n')).slice(0,180).join('') : ''
    const body:Request = preview && latest ? latest.body : {question:question.trim(),mode,role,revision,context,allow_remote:false}
    if (!body.question) return
    const ctrl = new AbortController()
    active.current=ctrl
    setSeconds(0);setBusy(preview?'在线':'本地');setError('')
    if (!preview) decline()
    try {
      const data = await post<Result>('/courses/'+cid+'/chat',{
        ...body,allow_remote:!!preview,consent_token:preview?preview.token:undefined
      },preview?preview.idempotency_key:undefined,ctrl.signal)
      if(ctrl.signal.aborted) return
      setHistory(h=>[...(preview?h.slice(0,-1):h),{body,data}].slice(-20))
      if (!preview) setQuestion('')
      else if (!hasReply(data)) setQuestion(body.question)
    } catch (e) {
      if(ctrl.signal.aborted)return
      if(e instanceof ApiError && e.status===409){
        clear();refresh()
      } else if (preview) {
        setHistory(h=>h.map(t=>t.data.preview?{...t,data:{...t.data,preview:null,notice:'请重新预览后再发送。'}}:t))
        setQuestion(body.question)
      }
      setError((e as Error).message)
    } finally {
      if(active.current===ctrl){active.current=null;setBusy('')}
    }
  }
  return <>
    <button type="button" className="chat-open" onClick={()=>{
      drawer.current?.showModal();input.current?.focus()
    }}><MessageCircle size={20}/>AI 对话</button>
    <dialog className="chat-panel" aria-label="课程 AI 对话" ref={drawer}
      onClick={e=>{if(e.target===e.currentTarget)drawer.current?.close()}}>
      <div className="chat-body">
        <div className="chat-head">
          <div className="row spread"><h2>课程 AI 对话</h2><div className="row">
            <button className="text-btn" disabled={!!busy} onClick={clear}>新对话</button>
            <button className="icon" aria-label="模型服务设置" onClick={settings}><Settings2 size={19}/></button>
            <button className="icon" aria-label="收起对话" onClick={()=>drawer.current?.close()}><X/></button>
          </div></div>
          <p className="muted">{title} · V{revision}</p>
          <div className="chat-modes" role="group" aria-label="回答模式">
            {(['strict','tutor'] as const).map(key=>
              <button key={key} type="button" aria-pressed={mode===key} disabled={!!busy}
                onClick={()=>switchMode(key)}>{modes[key]}</button>)}
          </div>
          <p className="chat-policy">{mode==='strict'
            ? '只依据所选资料回答。依据不足时会提示你。'
            : '可用通用知识举例、推导和解题。AI 补充会单独标注。'}</p>
        </div>
        <div className="chat-feed" role="log" aria-label="本次对话">
          {!available&&<div className="note">在线模型未启用，可以先查看本地原文。<button className="text-btn" onClick={settings}>配置模型服务 →</button></div>}
          {!history.length&&<div className="chat-empty">
            <Sparkles size={30}/><h3>想先弄懂哪一点？</h3>
            <p>教材、课件、作业任选一种即可。先预览原文，再决定是否发送。</p>
            {(mode==='strict'
              ? ['这份资料的核心概念是什么？','原文列出了哪些条件？','请归纳资料中的重点']
              : ['请举个生活中的例子','请分步讲解这道题','请给我一道类似的练习题']).map(q=>
              <button key={q} onClick={()=>{setQuestion(q);input.current?.focus()}}>{q}</button>)}
          </div>}
          {history.map(({body,data},i)=><article key={i} ref={i===history.length-1?last:null}>
            <p className="chat-q">{body.question}</p>
            <b className="eyebrow">{modes[body.mode]} · {hasReply(data)?'AI 讲解 · 已完成':data.usage.calls?'本次结果':'课程原文'} · {body.role?roles[body.role]:'全部资料'}</b>
            {data.answer&&<div className="chat-answer"><strong>依据资料</strong><p>{data.answer}</p></div>}
            {body.mode==='tutor'&&data.supplement&&<div className="chat-extra"><strong>AI 补充 · 通用知识</strong><p>{data.supplement}</p></div>}
            {!hasReply(data) && data.usage.calls>0 ? <div className="chat-failed" role="alert">
              <strong>{resultTitle(data.notice)} · {data.model}</strong>
              <p>{data.notice}</p>
              {resultTitle(data.notice)!=='本次未生成回答'
                ? <button className="text-btn" disabled={!!busy} onClick={()=>{decline();setQuestion(body.question);input.current?.focus()}}>补充问题 →</button>
                : <button className="text-btn" onClick={settings}>检查模型服务 →</button>}
            </div> : <p className="muted">{data.notice}</p>}
            {sources(data,setQuote)}
            {data.preview&&<div className="chat-consent">
              {body.context&&<p>附上轮对话节选<br/>{body.context}</p>}
              <p>{modes[body.mode]} · 将本题、以上原文和片段顺序、类型{body.context?'及上轮节选':''}发送至 {data.preview.provider}，使用 {data.model}，最多 1 次，可能计费。</p>
              <div className="row"><button className="btn primary" disabled={!!busy} onClick={()=>send(true)}>同意本次发送</button>
              <button className="text-btn" disabled={!!busy} onClick={decline}>仅看原文</button></div>
            </div>}
            {hasReply(data)&&data.usage.calls>0&&<small>{data.model} · 已调用 {data.usage.calls} 次</small>}
          </article>)}
        </div>
        <div className="chat-compose">
          {!busy&&!error&&latest?.data.usage.calls && hasReply(latest.data)
            ? <button className="text-btn" onClick={()=>last.current?.scrollIntoView?.({block:'start'})}>回答已完成 · 回到回答 ↑</button> : null}
          {busy&&<div className="row spread">
            <span role="status">{busy==='在线'?'等待模型完整回答':'正在查找原文'} · {seconds} 秒</span>
            <button className="text-btn" onClick={()=>stopWaiting(busy==='在线'?'已停止等待，已发出的请求可能仍会计费。':'已取消本地查找。')}>停止等待</button>
          </div>}
          {error&&<p className="error" role="alert">{error}</p>}
          <div className="row spread">
            <select aria-label="资料范围" value={role??''} disabled={!!busy}
              onChange={e=>{decline();setRole((e.target.value||null) as Request['role'])}}>
              <option value="">全部资料</option>
              {Object.entries(roles).map(([k,v])=><option key={k} value={k}>{v}</option>)}
            </select>
            {previous&&<label><input type="checkbox" checked={follow} disabled={!!busy}
              onChange={e=>{decline();setFollow(e.target.checked)}}/> 接续上轮</label>}
          </div>
          <div className="chat-input">
            <textarea ref={input} aria-label="输入课程问题" disabled={!!busy} rows={2} maxLength={300}
              placeholder="问问刚导入的资料…" value={question} onChange={e=>{decline();setQuestion(e.target.value)}}
              onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();void send()}}}/>
            <button aria-label="预览本次提问" disabled={!question.trim()||!!busy} className="btn primary" onClick={()=>send()}><ArrowUp size={20}/></button>
          </div>
          <small>Enter 预览 · Shift + Enter 换行 · 收起不会撤回已发送的请求</small>
        </div>
      </div>
    </dialog>
    {quote&&<EvidenceDrawer cid={cid} id={quote} onClose={()=>setQuote('')}/>}
  </>
}
