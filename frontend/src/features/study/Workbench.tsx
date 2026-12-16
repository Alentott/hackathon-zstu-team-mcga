import { useEffect, useRef, useState } from 'react'
import { ArrowRight, Clock3, FileSearch, Flag, Route, TriangleAlert } from 'lucide-react'
import { api, ApiError, key, post, type ConceptMap, type Course, type Current, type Run, type Report } from '../../api/client'
import type {components} from '../../api/schema'
import EvidenceDrawer from '../evidence/EvidenceDrawer'
import Ask from '../ask/Ask'
import Map from './Map'
import Practice from './Practice'
import './study.css'

type Props = {course:Course,rid?:string,report:boolean,compact:boolean,go:(path:string,replace?:boolean)=>void,refresh:()=>void}
const reasons = {required:'要求掌握',confident_wrong:'高把握错题',wrong:'错题优先',unseen:'尚未练习',revisit:'巩固练习'}
const states = {pending:'未开始',learning:'进行中',passed:'首答正确',retested:'复测通过',needs_review:'待复习'}

function Warnings({items,view}:{items:ConceptMap['warnings'],view:(id:string)=>void}) {
  if (!items.length) return null
  return <details className="note">
    <summary>资料待确认 · {items.length}</summary>
    <p>同一要求存在不同说法时，请向老师确认。</p>
    {items.map((w,i)=><div key={i} className="row"><b>{w.label}</b>
      {w.evidence_ids.map((id,j)=><button className="text-btn" key={id} onClick={()=>view(id)}>原文 {j+1}</button>)}
    </div>)}
  </details>
}

function Summary({data,map,view,restart}:{data:Report,map:ConceptMap,view:(id:string)=>void,restart:()=>void}) {
  const next = map.nodes.find(n=>n.layer==='concept'&&n.concept_id===data.next_concept_id)
  return <section className="panel stack">
    <h2 className="row"><Flag/>复习报告 · {data.state==='active'?'进行中':'已完成'}</h2>
    {data.stale&&<p className="note">课程版本已更新，这是历史报告。</p>}
    <div className="report-totals">{[['总作答',data.attempt_count],['首答正确',data.first_correct],['复测通过',data.retested_count]].map(([name,n])=>
      <div key={name}><b>{n}</b>{name}</div>)}</div>
    <h3>仍待练习</h3><p>{data.needs_review.map(n=>n.label).join('、')||'本轮暂无待练习站点。'}</p>
    {!data.stale&&<Warnings items={data.unresolved} view={view}/>}
    {next&&<p>建议下一站：{next.label}</p>}
    <p className="muted">仅反映本轮练习情况，不是正式成绩。</p>
    <button className="btn primary" onClick={restart}>规划下一轮<ArrowRight size={16}/></button>
  </section>
}

export default function Workbench({course,rid,report,go,compact,refresh}:Props) {
  const path = `/courses/${course.id}`
  const route = `${path}/runs/${rid}`
  const [map,setMap] = useState<ConceptMap>()
  const [state,setState] = useState<Current>()
  const [summary,setSummary] = useState<Report>()
  const [minutes,setMinutes] = useState<5|15>(5)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [reload,setReload] = useState(0)
  const [tab,setTab] = useState('练习')
  const [evidence,setEvidence] = useState<string>()
  const [ask,setAsk] = useState(false)
  const pending = useRef({request:'',id:''})
  const live = useRef(true)
  const run = state?.run
  const current = run?.steps[run.cursor]
  useEffect(()=>{
    const ctrl = new AbortController()
    live.current=true
    const options = {signal:ctrl.signal}
    async function load() {
      setError('')
      const graph=await api<ConceptMap>(path+'/map',options)
      setMap(graph)
      if(!rid) return
      if(report) setSummary(await api<Report>(route+'/report',options))
      else {
        const latest = await api<Current>(route+'/current',options)
        if (latest.run.next_action==='summary') go(route+'/report',true)
        else setState(latest)
      }
    }
    load().catch(e=>{if(!ctrl.signal.aborted)setError(e.message)})
    return ()=>{ctrl.abort();live.current=false}
  },[path,route,rid,report,reload,go])

  async function act(name:string,body:object) {
    if(busy) return
    setBusy(true)
    setError('')
    const request = JSON.stringify([name,body])
    if(pending.current.request!==request) pending.current={request,id:key()}
    try {
      const id = pending.current.id
      if(name==='start') {
        const created=await post<Run>(path+'/runs',body,id)
        if(live.current) go(`${path}/runs/${created.id}`)
        return
      }
      if(name==='challenge') return await post<components['schemas']['ChallengeResult']>(route+'/challenge',body,id)
      await post(route+'/'+name,body,id)
      if(live.current) {
        const latest=await api<Current>(route+'/current')
        if (!live.current) return
        if(latest.run.next_action==='summary') {go(route+'/report',true);return}
        setState(latest)
        window.scrollTo(0,0)
        setMap(await api<ConceptMap>(path+'/map'))
      }
    } catch(e) {
      setError((e as Error).message)
      if(e instanceof ApiError&&e.status===409) {
        setState(undefined)
        setReload(n=>n+1)
        refresh()
      }
    } finally {setBusy(false)}
  }
  const concepts = map?.nodes.filter(n=>n.layer==='concept')??[]
  const view = (id:string)=>setEvidence(id)
  const restart = ()=>go(path+'/study')
  return <div className="study">
    <div className="study-tabs">{['练习','路线','地图'].map(name=>
      <button key={name} className="btn small" aria-pressed={tab===name} onClick={()=>setTab(name)}>{name}</button>)}
      <button className="btn small" onClick={()=>setAsk(true)}>查证</button>
    </div>
    <aside className={'stack rail '+(tab==='路线'?'shown':'')}>
      <div className="panel stack"><h3 className="row"><Route size={19}/>复习路线</h3>
        {run&&<div className="eyebrow">第 {run.cursor+1} 站 / 共 {run.steps.length} 站</div>}
        {run?run.steps.map((step,i)=><div className={'station '+(run.cursor===i?'active':'')} key={step.concept_id}>
          <b>0{i+1}　{step.label}</b><small>{states[step.state]} · {reasons[step.reason]}</small>
        </div>):<>
          <p className="muted">已关联知识点 · {concepts.length}</p>
          {concepts.map(n=><div className="station" key={n.id}>{n.label}</div>)}
        </>}
        {rid&&(!report||(summary?.state==='active'&&!summary.stale))&&
          <button className="btn small" onClick={()=>go(report?route:route+'/report')}>{report?'返回练习':'预览报告'}</button>}
      </div>
      <button className="btn" onClick={()=>setAsk(true)}><FileSearch size={17}/>查找证据</button>
    </aside>
    <div className={'stack study-center '+(tab==='练习'?'shown':'')}>
      {error&&<section className="panel stack" role="alert">
        <p className="error row"><TriangleAlert size={18}/>{error}</p>
        <div className="row"><button className="btn small" onClick={()=>setReload(n=>n+1)}>刷新状态</button>
          <button className="btn small" onClick={()=>go(path+'/sources')}>查看课程资料</button>
          {rid&&<button className="btn small" onClick={restart}>新建路线</button>}</div>
      </section>}
      {map&&!rid&&<section className="panel stack plan">
        <div className="eyebrow">01 / 规划路线</div><h2>这次想复习多久？</h2>
        <p className="muted">{course.mode==='demo'?'这是合成样课，内容不代表真实考试范围。':'复习顺序根据已确认的关联和错题安排。'}时间仅供参考，不限时。</p>
        <div className="durations">{([5,15] as const).map(m=><button key={m} aria-pressed={minutes===m} onClick={()=>setMinutes(m)}>
          <Clock3 size={20}/><b>{m} 分钟</b><span>{m===5?'快速练习 · 1 站':'综合练习 · 最多 3 站'}</span>
        </button>)}</div>
        {concepts.length?<button className="btn primary" disabled={busy} onClick={()=>act('start',{minutes,revision:map.revision})}>
          开始复习<ArrowRight size={18}/></button>:<button className="btn primary" onClick={()=>go(path+'/sources')}>确认知识点并添加练习</button>}
        <Warnings items={map.warnings} view={view}/>
      </section>}
      {state&&current&&<section className="panel stack practice">
        <div className="row spread"><strong>第 {run!.cursor+1} / {run!.steps.length} 站　{current.label}</strong>
          <button className="text-btn" onClick={()=>setAsk(true)}><FileSearch size={16}/>查证</button></div>
        <Practice key={run?.current_question_id} state={state} path={path} act={act} view={view} busy={busy}/>
      </section>}
      {map&&summary&&<Summary data={summary} map={map} view={view} restart={restart}/>}
      {!error&&(!map||(rid&&!state&&!summary))&&<p role="status">正在加载复习内容…</p>}
    </div>
    <aside className={'stack map-aside '+(tab==='地图'?'shown':'')}>
      {map&&<Map map={map} compact={compact} current={current?.concept_id} view={view}/>}
    </aside>
    {ask&&map&&<Ask path={path} revision={map.revision} close={()=>setAsk(false)} view={view}/>}
    {evidence&&<EvidenceDrawer cid={course.id} id={evidence} onClose={()=>setEvidence(undefined)}/>}
  </div>
}
