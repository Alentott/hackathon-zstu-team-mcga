import { useEffect, useRef, useState } from 'react'
import { ArrowRight, CheckCircle2, Link2, ListPlus, Search } from 'lucide-react'
import { api, type Course, type ConceptMap, type Source } from '../../api/client'
import EvidenceDrawer from '../evidence/EvidenceDrawer'
import SourceSlots from './SourceSlots'
import AlignmentEditor from './AlignmentEditor'
import QuestionEditor from './QuestionEditor'
import EvidenceSearch from './EvidenceSearch'
import LearningSetup from './LearningSetup'
import { Materials, message, type LearningSetupTrigger } from './materials'
import './sources.css'

interface Props {
  course: Course
  onChange: () => void
  onStudy: () => void
  onMindmap?: () => void
}

export default function Sources(props: Props) {
  return <CourseSources key={props.course.id} {...props} />
}

const tools = [
  { title: '查找原文', Icon: Search },
  { title: '确认关联', Icon: Link2 },
  { title: '添加练习', Icon: ListPlus },
]

function CourseSources({ course, onChange, onStudy, onMindmap }: Props) {
  const base = `/courses/${encodeURIComponent(course.id)}`
  const [data, setData] = useState<{ sources: Source[]; map: ConceptMap }>()
  const [reload, setReload] = useState(0)
  const [refreshing, setRefreshing] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [tool, setTool] = useState(0)
  const [evidence, open] = useState('')
  const [saving, setSaving] = useState(false)
  const writeLock = useRef(false)
  const previousSources = useRef<Source[]>([])
  const [linkGeneration, setLinkGeneration] = useState(0)
  const demo = course.mode === 'demo'

  // T11: Learning setup trigger state
  const [learningSetupTrigger, setLearningSetupTrigger] = useState<LearningSetupTrigger | null>(null)
  const closeLearningSetup = () => setLearningSetupTrigger(null)

  function refresh() {
    open('')
    setRefreshing(true)
    setReload(current => current + 1)
  }

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setRefreshing(true)
    setError('')
    open('')
    Promise.all([
      api<{ items: Source[] }>(`${base}/sources`, { signal }),
      api<ConceptMap>(`${base}/map`, { signal }),
    ]).then(([list, map]) => {
      if (signal.aborted) return
      const retired = previousSources.current.some(old =>
        !list.items.some(item => item.id === old.id && item.version === old.version))
      if (retired) {
        open('')
        setLinkGeneration(current => current + 1)
      }
      previousSources.current = list.items
      setData({ map, sources: list.items })
    }).catch(reason => {
      if (!signal.aborted) setError(message(reason))
    }).finally(() => { if (!signal.aborted) setRefreshing(false) })
    return () => controller.abort()
  }, [base, reload, course.revision])

  const locked = saving || refreshing || !!error
  const hasConcepts = data?.map.nodes.some(node => node.layer === 'concept')
  return (
    <section className="src-page stack">
      <header className="src-title row">
        <div>
          <div className="eyebrow">MATERIALS / REV. {data?.map.revision ?? course.revision}</div>
          <h1>资料与练习</h1>
        </div>
        <div className="row">
          {onMindmap && (
            <button className="btn" disabled={locked} onClick={onMindmap}>生成导图</button>
          )}
          {hasConcepts && (
            <button className="btn primary" disabled={locked} onClick={onStudy}>
              {demo ? '前往学习' : '查看知识地图'} <ArrowRight size={18} />
            </button>
          )}
        </div>
      </header>
      {demo && <div className="src-note">示例课程 · 内容与练习均为合成示例，不代表学校官方。答案仅在作答后展示。</div>}
      {error && <div role="alert" className="error row">{error}<button className="btn small" onClick={refresh}>重新读取</button></div>}
      {refreshing && !data && <p role="status">正在读取课程资料…</p>}
      {data && (
        <Materials.Provider value={{
          base, course, ...data, locked, open, refresh,
          begin() {
            if (locked || writeLock.current) return false
            writeLock.current = true
            setSaving(true)
            return true
          },
          end() {
            writeLock.current = false
            setSaving(false)
          },
          saved(text, resetLinks) {
            setNotice(text)
            if (resetLinks) setLinkGeneration(current => current + 1)
            refresh()
            onChange()
          },
          // T11: Learning setup trigger
          learningSetupTrigger,
          setLearningSetupTrigger,
        }}>
          <SourceSlots key={`slots-${linkGeneration}`} />
          {notice && <div role="status" className="src-note row"><CheckCircle2 size={17} />{notice}</div>}
          <section className="panel src-tools" key={linkGeneration} aria-label="资料工具">
            <div className="src-tabs">
              {tools.slice(0, demo ? 2 : 3).map(({ title, Icon }, index) => (
                <button key={title} className="btn" aria-pressed={tool === index} onClick={() => setTool(index)}>
                  <Icon aria-hidden size={17} />{title}
                </button>
              ))}
            </div>
            {!data.sources.length ? (
              <p className="muted">先添加一份资料，就可以按关键词查找原文。没有练习也能查证。</p>
            ) : (
              <>
                <div hidden={tool !== 0}><EvidenceSearch key={data.map.revision} /></div>
                <div hidden={tool !== 1}><AlignmentEditor /></div>
                {!demo && <div hidden={tool !== 2}><QuestionEditor /></div>}
              </>
            )}
          </section>
          {evidence && <EvidenceDrawer cid={course.id} id={evidence} onClose={() => open('')} />}

          {/* T11: Learning setup dialog */}
          {learningSetupTrigger && (
            <LearningSetup
              sourceId={learningSetupTrigger.sourceId}
              role={learningSetupTrigger.role}
              revision={learningSetupTrigger.revision}
              deduplicated={learningSetupTrigger.deduplicated}
              onClose={closeLearningSetup}
            />
          )}
        </Materials.Provider>
      )}
    </section>
  )
}
