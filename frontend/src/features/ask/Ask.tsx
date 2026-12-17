import { useEffect, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import Modal from '../../components/Modal'
import RemoteConsent, {type Preview} from '../../components/RemoteConsent'
import { post, type Answer } from '../../api/client'
import { citation } from '../evidence/QuotePanel'

const intents = {source:'找原文',explain:'解释',compare:'对比',scope:'课程范围'}
const labels = {quoted:'原文摘录',derived:'条件推导',conflict:'资料冲突',insufficient:'证据不足',unavailable:'讲解暂不可用'}

export function AnswerPanel({data,view}:{data:Answer,view:(id:string)=>void}) {
  return <section className="stack" aria-live="polite">
    <h3>{labels[data.status]}</h3>
    {data.notice&&<p className="note">{data.notice}</p>}
    {data.diagnosis?.reason_code&&<p className="muted">诊断码 {data.diagnosis.reason_code}</p>}
    {data.claims.filter(c=>c.kind==='derived').map((c,i)=><div key={i}>
      {c.conditions.length>0&&<p className="muted">条件：{c.conditions.join('；')}</p>}
      <p>{c.text}</p>
      {c.evidence_ids.map(id=><button key={id} className="text-btn" onClick={()=>view(id)}>
        依据 {data.evidence.findIndex(e=>e.id===id)+1}
      </button>)}
    </div>)}
    {data.evidence.map((e,i)=><div className="quote-card" key={e.id}>
      <button onClick={()=>view(e.id)}>{i+1}. {citation(e)}</button><p>{e.quote}</p>
    </div>)}
    <p className="muted">{data.cache==='hit'?'应用缓存':data.usage.calls?'在线请求':'本地处理'} · 模型调用 {data.usage.calls} 次
      {data.usage.calls>0&&(data.usage.usage_state==='unknown'?' · 用量未知':
        ` · 输入 ${data.usage.input_total}（命中 ${data.usage.cached_input}） · 输出 ${data.usage.output_total} Token`)}</p>
  </section>
}

export default function Ask({path,revision,close,view}:{path:string,revision:number,close:()=>void,view:(id:string)=>void}) {
  const [question,setQuestion]=useState('')
  const [intent,setIntent]=useState<keyof typeof intents>('source')
  const [result,setResult]=useState<Answer>()
  const [preview,setPreview]=useState<Preview>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const active=useRef<AbortController | null>(null)
  useEffect(()=>()=>active.current?.abort(),[])
  function reset(){
    setResult(undefined)
    setPreview(undefined)
    setError('')
  }
  async function ask(approval?:Preview) {
    if(active.current||!question.trim())return
    const controller=new AbortController()
    active.current=controller
    if(!approval)reset()
    setError('')
    setBusy(true)
    try {
      const answer = await post<Answer>(path+'/ask',{
        revision,question:question.trim(),intent,allow_remote:!!approval,consent_token:approval?.token
      },approval?.idempotency_key,controller.signal)
      if(controller.signal.aborted)return
      setResult(answer)
      setPreview(answer.remote_preview??undefined)
    } catch(e){
      if(!controller.signal.aborted)setError((e as Error).message)
    } finally{
      active.current=null
      if(!controller.signal.aborted)setBusy(false)
    }
  }
  return <Modal title="查找证据" drawer close={close}>
    <div className="row">{(Object.keys(intents) as Array<keyof typeof intents>).map(i=>
      <button key={i} className={'btn small '+(i===intent?'dark':'')} disabled={busy} onClick={()=>{setIntent(i);reset()}}>{intents[i]}</button>)}</div>
    <textarea maxLength={500} aria-label="问题" placeholder="输入关键词或问题，最多 500 字" value={question} disabled={busy} onChange={e=>{setQuestion(e.target.value);reset()}}/>
    <p className="muted">先从课程资料中查证。在线讲解需要逐次确认，没有授权不会外发。</p>
    <button className="btn primary" disabled={busy||!question.trim()} onClick={()=>ask()}><Search size={18}/>{busy&&!preview?'查找中…':'本地查证'}</button>
    {error&&<p role="alert" className="error">{error}</p>}
    {result&&<AnswerPanel data={result} view={view}/>}
    {preview&&<RemoteConsent preview={preview} subject={question.trim()} purpose="讲解" busy={busy}
      approve={()=>ask(preview)} cancel={()=>setPreview(undefined)}/>}
  </Modal>
}
