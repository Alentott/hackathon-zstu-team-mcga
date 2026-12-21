import { Component, lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowLeft, ChartNoAxesColumn, CircleHelp, HardDrive, Settings2, Trash2 } from 'lucide-react'
import { api, connect, type Course } from './api/client'
import Guide from './features/guide/Guide'
import CourseChat from './features/chat/CourseChat'
import Home from './features/home/Home'
import Settings from './features/settings/Settings'
import Modal from './components/Modal'
import './styles/tokens.css'
import './styles/layout.css'
import './styles/print.css'

import Usage from './features/usage/Usage'

const Sources = lazy(()=>import('./features/sources/Sources'))
const Workbench = lazy(()=>import('./features/study/Workbench'))
const MindMapPage = lazy(()=>import('./features/mindmap/MindMapPage'))

class Boundary extends Component<{children:ReactNode}> {
  state = {failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  render() {
    return this.state.failed ? <section className="panel stack" role="alert">
      <h2>页面未能加载</h2><button className="btn" onClick={()=>location.reload()}>重新加载</button>
    </section> : this.props.children
  }
}

function App() {
  const [path,setPath] = useState(location.pathname)
  const [courses,setCourses] = useState<Course[]>([])
  const [connection,setConnection] = useState<'连接中'|'已连接'|'连接失败'>('连接中')
  const [session,setSession] = useState<Awaited<ReturnType<typeof connect>>>()
  const [error,setError] = useState('')
  const [listError,setListError] = useState('')
  const [retry,setRetry] = useState(0)
  const [panel,setPanel] = useState<'guide'|'settings'|'usage'|'chatSettings'>()
  const [deleting,setDeleting] = useState<Course>()
  const [busy,setBusy] = useState(false)
  const [deleteError,setDeleteError] = useState('')
  const match = path.match(/^\/courses\/([^/]+)\/(study|sources|mindmap|runs\/([^/]+)(\/report)?)\/?$/)
  const course = courses.find(c=>c.id===match?.[1])
  const ready = connection==='已连接'
  const [compact,setCompact] = useState(()=>localStorage.getItem('tr-map')==='list')
  const [listUpdate,setListUpdate] = useState(0)
  const [chatDraft,setChatDraft] = useState<{question:string,context:string,nonce:number}>()
  const refresh = useCallback(()=>setListUpdate(n=>n+1),[])
  const go = useCallback((to:string,replace=false)=>{
    if (replace) history.replaceState(null,'',to)
    else if (to!==location.pathname) history.pushState(null,'',to)
    setPanel(undefined)
    setPath(to)
    window.scrollTo(0,0)
  },[])
  useEffect(()=>{
    const back = ()=>{setPath(location.pathname);setPanel(undefined);setDeleting(undefined);refresh()}
    const restore = (e:PageTransitionEvent)=>{if(e.persisted) location.reload()}
    window.addEventListener('popstate',back)
    window.addEventListener('pageshow',restore)
    return ()=>{window.removeEventListener('popstate',back);window.removeEventListener('pageshow',restore)}
  },[refresh])
  useEffect(()=>{
    const ctrl = new AbortController()
    setConnection('连接中')
    setError('')
    setListError('')
    connect(ctrl.signal).then(info=>{
      if (!ctrl.signal.aborted) {
        setSession(info)
        setConnection('已连接')
      }
    }).catch(e=>{
      if(ctrl.signal.aborted) return
      setConnection('连接失败')
      setError(e.message)
    })
    return ()=>ctrl.abort()
  },[retry])
  const [loaded,setLoaded] = useState(false)
  useEffect(()=>{
    if(!ready) return
    const ctrl = new AbortController()
    setListError('')
    api<{items:Course[]}>('/courses',{signal:ctrl.signal}).then(({items})=>{
      if(ctrl.signal.aborted) return
      setCourses(items)
      setLoaded(true)
    }).catch(e=>{
      if(ctrl.signal.aborted) return
      if(e.status===0||e.status===401) {
        setConnection('连接失败')
        setError(e.message)
        if(e.status===401) {
          setCourses([])
          setLoaded(false)
          setPanel(undefined)
          setDeleting(undefined)
        }
      } else setListError(e.message||'暂时无法读取课程。')
    })
    return ()=>ctrl.abort()
  },[ready,listUpdate])
  function remove(c:Course) {setDeleteError('');setDeleting(c)}
  async function confirmDelete() {
    if (!deleting||busy) return
    setBusy(true)
    try {
      await api(`/courses/${deleting.id}`,{method:'DELETE'})
      setCourses(old=>old.filter(c=>c.id!==deleting.id))
      setDeleting(undefined)
      go('/',true)
      refresh()
    } catch (e) {setDeleteError((e as Error).message)}
    finally {setBusy(false)}
  }
  const base=course?`/courses/${course.id}`:''
  const sources = match?.[2]==='sources'
  const mindmap = match?.[2]==='mindmap'
  const loading = <p className="panel" role="status">正在载入…</p>
  return <>
    <header className="app-header">
      <div className="wrap row spread">
        <button className="brand" onClick={()=>{go('/');refresh()}} aria-label="TraceReview 首页">
          <img src="/mark.svg" alt="" width="40" height="40"/>TraceReview
        </button>
        <div className="utilities row">
          <span className={`connection ${ready?'connected':''}`} role="status"><i/>{ready?(session?.can_manage_models?'本地已连接':'已连接'):connection}</span>
          <span className="separator"/>
          <button className="text-btn" aria-label="使用指南" onClick={()=>setPanel('guide')}><CircleHelp size={18}/><span>使用指南</span></button>
          <button className="icon" aria-label="设置" onClick={()=>setPanel('settings')}><Settings2 size={20}/></button>
        </div>
      </div>
    </header>
    <main className="wrap">
      {error&&<div className="note row spread" role="alert">{error}<button className="btn small" onClick={()=>setRetry(v=>v+1)}>重新连接</button></div>}
      {listError&&<div className="note row spread" role="alert">课程列表加载失败：{listError}<button className="btn small" onClick={refresh}>重新加载课程</button></div>}
      {listError&&!loaded ? null : path==='/' ? <Home courses={courses} ready={ready&&loaded} remove={remove} open={(c,section)=>{
        setCourses(old=>[c,...old.filter(o=>o.id!==c.id)])
        go(`/courses/${c.id}/${section}`)
        refresh()
      }}/> : !loaded?loading:course ? <Boundary key={path}>
        <section className="course-head">
          <div className="row">
            <button className="btn primary course-back" aria-label="返回首页" title="返回首页" onClick={()=>go('/')}><ArrowLeft size={22} strokeWidth={2.5}/></button>
            <h2>{course.title}</h2><span className="tag">{course.mode==='demo'?'合成样课':'自建'} · V{course.revision}</span>
          </div>
          <nav className="row">
            <button className={'btn small '+(sources?'dark':'')} onClick={()=>go(base+'/sources')}>课程资料</button>
            <button className={'btn small '+(!sources&&!mindmap?'dark':'')} onClick={()=>go(base+'/study')}>复习工作台</button>
            <button className={'btn small '+(mindmap?'dark':'')} onClick={()=>go(base+'/mindmap')}>AI 导图</button>
            <button className="text-btn" onClick={()=>setPanel('usage')}><ChartNoAxesColumn size={16}/>用量</button>
            <button className="icon" aria-label="删除课程" onClick={()=>remove(course)}><Trash2 size={17}/></button>
          </nav>
        </section>
        <Suspense fallback={loading}>
          {sources?<Sources course={course} onChange={refresh} onStudy={()=>go(base+'/study')} onMindmap={()=>go(base+'/mindmap')}/>:
            mindmap?<MindMapPage course={course} onAsk={(question,context)=>setChatDraft({question,context,nonce:Date.now()})}/>:
            <Workbench course={course} rid={match?.[3]} report={!!match?.[4]} go={go} compact={compact} refresh={refresh}/>}
        </Suspense>
      </Boundary> : <div className="stack panel"><h2>页面不存在，或课程已过期</h2><button className="btn" onClick={()=>go('/')}>返回首页</button></div>}
    </main>
    {course && session?.can_manage_models && <CourseChat key={course.id+'-'+course.revision}
      cid={course.id} revision={course.revision} title={course.title} refresh={refresh}
      settings={()=>setPanel('chatSettings')} available={session.generation_available} draft={chatDraft}/>}
    <footer className="wrap row spread">
      <span className="row"><HardDrive size={16}/>{session?.generation_available?'本地优先 · 在线处理需逐次授权':session?.can_manage_models?'本地模式 · 资料仅保存在本机':'远程生成未启用'}</span>
      <span className="version">TRACEREVIEW v0.00.3 <i/></span>
    </footer>
    {panel==='guide'&&<Guide close={()=>setPanel(undefined)}/>}
    {(panel==='settings'||panel==='chatSettings')&&<Settings startModels={panel==='chatSettings'} compact={compact} setCompact={value=>{
      setCompact(value);localStorage.setItem('tr-map',value?'list':'map')
    }} close={()=>setPanel(undefined)} cid={course?.id}
      canManage={!!session?.can_manage_models} available={!!session?.generation_available}
      onChange={()=>setRetry(v=>v+1)}/>}
    {panel==='usage'&&course&&<Modal title="用量记录" drawer close={()=>setPanel(undefined)}>
      <Usage cid={course.id}/>
    </Modal>}
    {deleting&&<Modal title="删除课程？" close={()=>{if(!busy)setDeleting(undefined)}}>
      <p>将永久删除「{deleting.title}」的资料、关联、练习、复习记录、缓存和用量记录。此操作无法撤销。</p>
      {deleteError&&<p className="error">{deleteError}</p>}
      <div className="row"><button className="btn" disabled={busy} onClick={()=>setDeleting(undefined)}>取消</button>
        <button className="btn dark" disabled={busy} onClick={confirmDelete}>确认删除</button></div>
    </Modal>}
  </>
}

createRoot(document.getElementById('root')!).render(<Boundary><App/></Boundary>)
