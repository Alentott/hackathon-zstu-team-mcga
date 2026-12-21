import { useRef, useState } from 'react'
import { ArrowRight, Plus, Trash2, Upload } from 'lucide-react'
import { key, post, type Course } from '../../api/client'
import Modal from '../../components/Modal'
import CourseDrawing from './CourseDrawing'
import Assembly from './Assembly'
import './home.css'

type Props = {
  courses: Course[]
  ready: boolean
  open: (course: Course, section: 'study'|'sources')=>void
  remove: (course: Course)=>void
}

function EmptyFolder() {
  return <svg viewBox="0 0 94 76" width="88" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true">
    <path d="M13 64h62m4 0h7M4 64h5M7 31H2m3-3v6m75-24h8m-4-4v8M20 10l-3-5m-3 9-6-2"/>
    <path fill="#ffcf00" d="M14 61 9 22q0-3 3-3h20l7 6h31q3 0 3 3v33Z"/>
    <path fill="#fffef7" d="m23 49 5-32 33-8 10 7v37Z"/>
    <path d="m61 9-1 10 11-3m-35 8 17-4m-18 9 21-5"/>
    <path fill="#ffcf00" d="m14 61 6-28q0-3 4-3h55q4 0 3 4l-7 27q0 2-3 2H17Z"/>
    <path d="M29 38h12M28 42h7M65 58l5-6m-1 6 4-5" strokeWidth="1.4"/>
  </svg>
}

export default function Home({courses,ready,open,remove}:Props) {
  const [modal,setModal] = useState(false)
  const [title,setTitle] = useState('')
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const pending = useRef({body:'',id:''})
  async function create(mode: Course['mode']) {
    if(busy || !ready) return
    const payload = {title:mode==='demo'?'数据结构 · 栈与队列':title.trim(),mode}
    const body = JSON.stringify(payload)
    if (body!==pending.current.body) pending.current = {body,id:key()}
    setBusy(true)
    setError('')
    try {
      const course = await post<Course>('/courses',payload,pending.current.id)
      open(course,mode==='demo'?'study':'sources')
    } catch(e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }
  function showForm() {
    setError('')
    setModal(true)
  }
  return <>
    <section className="drawing">
      <i/><i/><i/><i/>
      <div className="intro">
        <div className="project"><span className="slashes"/> PROJECT NO. 001 <span className="separator"/> 可追溯复习</div>
        <h1>先做一题，<br/>再翻回<em>证据</em>。</h1>
        <p>把教材、课件和习题串成一条复习路线。<br/>答错时回到原页查证，再换一道题验证。</p>
        <div className="hero-actions">
          <button className="btn primary" disabled={!ready||busy} onClick={()=>create('demo')}>
            {busy&&!modal?'正在创建样课…':'体验示例课程'}<ArrowRight size={20}/>
          </button>
          <button className="btn" disabled={!ready||busy} onClick={showForm}><Upload size={18}/>导入我的资料</button>
        </div>
        {!modal&&error&&<p className="error" role="alert">{error}</p>}
      </div>
      <figure>
        <Assembly/>
        <figcaption>FIG. 01 <span>/</span> 资料装配示意</figcaption>
      </figure>
    </section>
    <section className="recent">
      <div className="recent-head">
        <h2 className="row"><span className="slashes" aria-hidden="true"/>最近课程 <span className="count">{courses.length}</span></h2>
        <div className="index-rule" aria-hidden="true"><span>FIG. 02　/　课程索引</span></div>
        <button className="btn new-course" onClick={showForm} disabled={busy||!ready}><Plus size={17}/>新建课程</button>
      </div>
      {courses.length===0 ? <div className="empty">
        <EmptyFolder/>
        <div><strong>{ready?'还没有课程':'等待连接本地服务'}</strong>
          <p>{ready?'体验示例课程或导入自己的资料，课程将保存在这里。':'连接后即可查看最近的课程。'}</p>
        </div>
      </div> : <div className="courses">
        {courses.map((c,i)=><article key={c.id} className="course-item">
          <button className="course-entry" onClick={()=>open(c,c.mode==='demo'?'study':'sources')}>
            <CourseDrawing/>
            <span className="course-caption">
              <span className="file-ref" aria-hidden="true">FILE {String(i+1).padStart(2,'0')} / REV. {String(c.revision).padStart(2,'0')}</span>
              <strong>{c.title}</strong>
            </span>
            <span className="course-leader" aria-hidden="true"/>
            <span className="course-kind">{c.mode==='demo'?'合成样课':'自建课程'}</span>
            <span className="course-enter"><ArrowRight size={20} strokeWidth={2.3}/></span>
          </button>
          <button className="icon course-remove" aria-label={`删除${c.title}`} onClick={()=>remove(c)}><Trash2 size={17}/></button>
        </article>)}
      </div>}
    </section>
    {modal&&<Modal title="新建课程" close={()=>{if(!busy){setModal(false);setError('')}}}>
      <form className="stack" onSubmit={e=>{e.preventDefault();void create('custom')}}>
        <label>课程名称<input required maxLength={80} value={title} onChange={e=>setTitle(e.target.value)} placeholder="例如：数据结构" autoFocus/></label>
        <p className="muted">创建后可导入教材、课件和习题。请只上传有权使用的资料。</p>
        {error&&<p className="error" role="alert">{error}</p>}
        <button className="btn primary" disabled={busy||!title.trim()}>{busy?'正在创建…':'新建并导入'}<ArrowRight size={18}/></button>
      </form>
    </Modal>}
  </>
}
