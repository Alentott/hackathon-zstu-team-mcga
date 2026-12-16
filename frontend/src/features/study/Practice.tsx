import { useEffect, useState } from 'react'
import { ArrowRight, Check, CircleCheck, FileSearch, RotateCw } from 'lucide-react'
import { api, type Current, type Evidence } from '../../api/client'
import { citation } from '../evidence/QuotePanel'
import type { components } from '../../api/schema'

type Judge = components['schemas']['ChallengeResult']
type Challenge = components['schemas']['Challenge']
type Action = (name:string, payload:object)=>Promise<Judge|undefined>

function Quote({path,id,view,select,chosen}:{
  path:string,id:string,view:(id:string)=>void,select?:(id:string)=>void,chosen?:string
}) {
  const [evidence,setEvidence] = useState<Evidence>()
  const [failed,setFailed] = useState(false)
  const [retry,setRetry] = useState(0)
  useEffect(()=>{
    const ctrl = new AbortController()
    setFailed(false)
    setEvidence(undefined)
    api<Evidence>(path+'/evidence/'+id,{signal:ctrl.signal})
      .then(item=>{if(!ctrl.signal.aborted)setEvidence(item)})
      .catch(()=>{if(!ctrl.signal.aborted)setFailed(true)})
    return ()=>ctrl.abort()
  },[path,id,retry])
  return <div className="quote-card">
    <button onClick={()=>failed?setRetry(n=>n+1):view(id)}><FileSearch size={16}/>{evidence?citation(evidence):failed?'重试加载引文':'读取原文…'}</button>
    {evidence&&<p>{evidence.quote}</p>}
    {select&&<button className="btn small" aria-pressed={chosen===id} onClick={()=>select(id)}>{chosen===id?'已选择':'选择此依据'}</button>}
  </div>
}

function ChallengeCard({challenge,path,view,act,busy}:{
  challenge:Challenge,path:string,view:(id:string)=>void,act:Action,busy:boolean
}) {
  const [option,setOption] = useState('')
  const [ev,setEv] = useState('')
  const [result,setResult] = useState<Judge>()
  if(result) return <p className="note" role="status">{result.correct?'找对了。':'需要再核对。'}{result.reason}</p>
  return <details className="challenge">
    <summary>找错挑战 · 可跳过</summary>
    <div className="stack">
      <strong>选出错误说法，再选一条纠正它的依据。</strong>
      {challenge.options.map(o=><button className="choice" key={o.id} aria-pressed={option===o.id} onClick={()=>setOption(o.id)}>{o.text}</button>)}
      {challenge.evidence_ids.map(id=><Quote key={id} id={id} path={path} view={view} select={setEv} chosen={ev}/>)}
      <button disabled={busy||!ev||!option} className="btn" onClick={async()=>setResult(await act('challenge',{
        challenge_id:challenge.id,option_id:option,evidence_id:ev
      }))}>提交挑战</button>
    </div>
  </details>
}

export default function Practice({state,path,view,act,busy}:{
  state:Current,path:string,view:(id:string)=>void,act:Action,busy:boolean
}) {
  const [choice,setChoice] = useState('')
  const [confidence,setConfidence] = useState('')
  const {run,question:q,last_feedback:f} = state
  if(q) return <>
    <div className="eyebrow">{q.phase==='initial'?'首次练习':'换题复测'}　/　单选题</div>
    <h2>{q.prompt}</h2>
    <div className="choices">{q.choices.map((c,i)=>
      <button className="choice" disabled={busy} key={c.id} aria-pressed={choice===c.id} onClick={()=>setChoice(c.id)}>
        <b>{String.fromCharCode(i+65)}</b>{c.text}{choice===c.id&&<Check size={18}/>}
      </button>)}</div>
    <div className="row confidence">你的把握？
      <button className="btn small" aria-pressed={confidence==='high'} onClick={()=>setConfidence('high')}>很确定</button>
      <button className="btn small" aria-pressed={confidence==='low'} onClick={()=>setConfidence('low')}>不太确定</button>
    </div>
    <button className="btn primary" disabled={!choice||!confidence||busy} onClick={()=>act('attempts',{
      revision:run.revision,question_id:q.id,choice_id:choice,confidence
    })}>提交答案<ArrowRight size={17}/></button>
  </>
  if(!f) return null
  return <>
    <h2 className="row">{f.correct?<CircleCheck/>:<RotateCw/>}
      {f.correct?run.steps[run.cursor].state==='retested'?'复测通过':'首答正确':'待复习'}</h2>
    <p>{f.prompt}</p>
    <div className="note">你的选择：{f.choice_text}　正确答案：<b>{f.answer_text}</b></div>
    <p>{f.explanation}</p>
    {f.trace.length>0&&<details><summary>查看推演步骤</summary>{f.trace.map((s,i)=><p key={i} className="trace">{i+1}. {s}</p>)}</details>}
    <h3>回到证据</h3>
    {f.evidence_ids.map(id=><Quote key={id} id={id} view={view} path={path}/>)}
    {f.challenge&&<ChallengeCard challenge={f.challenge} path={path} act={act} busy={busy} view={view}/>}
    <button className="btn primary" disabled={busy} onClick={()=>act('next',{expected_cursor:run.cursor,after_question_id:f.question_id})}>
      {run.has_retest?'换题验证':run.next_action==='review'?'下一步':'继续'}<ArrowRight size={17}/>
    </button>
  </>
}
