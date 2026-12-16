import { useEffect, useState } from 'react'
import { FileSearch, List, Network } from 'lucide-react'
import type {ConceptMap} from '../../api/client'

type Node = ConceptMap['nodes'][number]
const layers = ['scope','concept','practice'] as const
const names = {scope:'范围',concept:'概念',practice:'练习'}
const status = {neutral:'',conflict:'有争议',unseen:'未练',passed:'首答正确',needs_review:'待复习',retested:'复测通过'}

export default function Map({map,compact,current,view}:{
  map:ConceptMap,compact:boolean,current?:string,view:(id:string)=>void
}) {
  const [list,setList] = useState(compact)
  const [selected,setSelected] = useState<string>()
  useEffect(()=>setList(compact),[compact])
  const focus = map.nodes.find(n=>n.id===selected) ?? map.nodes.find(n=>n.layer==='concept'&&n.concept_id===current) ?? map.nodes[0]
  const positions = new globalThis.Map<string,{x:number,y:number,node:Node}>()
  const primary = current ?? focus?.concept_id
  const order = [...new Set(map.nodes.map(n=>n.concept_id))].sort((a,b)=>Number(b===primary)-Number(a===primary)||a.localeCompare(b))
  layers.forEach((layer,index)=>{
    const nodes = map.nodes.filter(n=>n.layer===layer)
      .sort((a,b)=>order.indexOf(a.concept_id)-order.indexOf(b.concept_id)||a.id.localeCompare(b.id)).slice(0,4)
    nodes.forEach((node,i)=>{
      const dx = (i-(nodes.length-1)/2)*(nodes.length>3?58:77)
      positions.set(node.id,{node,x:166+dx-index*15,y:33+index*80+dx*.18})
    })
  })
  return <div className="panel stack map-panel">
    <div className="row spread"><h3>知识地图</h3><button className="btn small" onClick={()=>setList(!list)}>
      {list?<Network size={15}/>:<List size={15}/>}{list?'轴测图':'清单'}</button></div>
    {!focus?<p className="muted">确认知识点关联后，地图将在这里显示。</p>:<>
      {list?<div className="map-list">{map.nodes.map(n=><button key={n.id} aria-pressed={focus.id===n.id} onClick={()=>setSelected(n.id)}>
        <small>{names[n.layer]} · {status[n.state]}</small> {n.label}
      </button>)}</div>:<div className="map-grid">
        <svg viewBox="0 0 304 234" role="group" aria-label="分层轴测图">
          <defs><pattern id="review" width="4" height="4" patternTransform="rotate(35)" patternUnits="userSpaceOnUse"><path d="M0 0V4" stroke="currentColor" strokeWidth="2"/></pattern></defs>
          {layers.map((l,i)=><g key={l} transform={`translate(${34-15*i} ${i*80+9})`}>
            <path d="M0 17 38 0 254 39 219 56Z" stroke="#bec0b9" fill="#fffef79e"/>
            <text x="225" y="15" fontSize="11">{names[l]}</text>
          </g>)}
          {map.edges.map(e=>{
            const a=positions.get(e.source), b=positions.get(e.target)
            if(!a||!b) return null
            return <line key={e.id} x1={a.x} y1={a.y} x2={b.x} y2={b.y} className={'edge '+e.state}/>
          })}
          {[...positions.values()].map(({node:n,x,y})=><g key={n.id} transform={`translate(${x} ${y})`}
            tabIndex={0} role="button" aria-label={`${names[n.layer]} ${n.label} ${status[n.state]}`} onClick={()=>setSelected(n.id)}
            onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setSelected(n.id)}}}>
            <title>{n.label}</title>
            {n.id===focus.id&&<circle r="16" fill="#ffcf00"/>}
            <g stroke="currentColor" strokeWidth="2" fill={n.state==='retested'?'currentColor':n.state==='needs_review'?'url(#review)':n.state==='passed'?'#ffcf00':'#fffef7'}>
              {n.layer==='concept'?<circle r="9"/>:<rect x="-7" y="-7" width="14" height="14" transform={n.layer==='practice'?'rotate(45)':undefined}/>}
            </g>
            {n.state==='conflict'&&<text textAnchor="middle" y="5">?</text>}
            {n.layer==='concept'&&<text fontSize="11" textAnchor="middle" y="28" stroke="var(--panel)" strokeWidth="4" paintOrder="stroke">{n.label.slice(0,5)}</text>}
          </g>)}
        </svg>
        <p>范围 → 概念 → 练习　┄ 待复习　● 复测通过</p>
      </div>}
      <div className="stack map-focus">
        <div className="eyebrow">{names[focus.layer]}　{status[focus.state]}</div>
        <strong>{focus.label}</strong>
        {focus.evidence_id&&<button className="btn small" onClick={()=>view(focus.evidence_id!)}><FileSearch size={16}/>查看原文</button>}
      </div>
    </>}
  </div>
}
