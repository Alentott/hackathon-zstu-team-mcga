import {useState} from 'react'
import {Search} from 'lucide-react'
import Modal from '../../components/Modal'
import manual from './使用指南.md?raw'
import './guide.css'

const topics = manual.trim().split(/^## /m).slice(1).map((section,index)=>{
  const [title,...entries]=section.trim().split(/^### /m)
  return {index,title:title.trim(),entries:entries.map(entry=>{
    const [heading,...body]=entry.trim().split('\n')
    return {heading,body:body.join('\n')}
  })}
})

export default function Guide({close}:{close:()=>void}) {
  const [query,setQuery]=useState('')
  const key=query.trim().toLowerCase()
  const results=topics.map(topic=>({
    ...topic,
    entries:topic.entries.filter(({heading,body})=>
      [topic.title,heading,body].some(text=>text.toLowerCase().includes(key)))
  })).filter(topic=>topic.entries.length)
  return <Modal title="使用指南" close={close}>
    <div className="user-guide">
      <label className="guide-search">
        <Search size={18} aria-hidden="true"/>
        <input type="search" aria-label="搜索使用指南" placeholder="搜索作业、模型服务、截断…" value={query}
          onChange={event=>setQuery(event.target.value)}/>
      </label>
      {key&&<div className="row spread guide-count">
        <span role="status">{results.length ? '找到 '+results.length+' 个主题':'没有匹配内容，试试“模型”或“导入”'}</span>
        <button className="text-btn" onClick={()=>setQuery('')}>清空搜索</button>
      </div>}
      {results.map(({index,title,entries})=>
        <details key={key+index.toString()} open={!!key||index===0}>
          <summary><span>{String(index+1).padStart(2,'0')}</span>{title}</summary>
          {entries.map(({heading,body})=><section key={heading}><strong>{heading}</strong><p>{body}</p></section>)}
        </details>)}
    </div>
    <button className="btn primary" onClick={close}>知道了</button>
  </Modal>
}
