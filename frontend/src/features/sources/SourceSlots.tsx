import { useState } from 'react'
import { BookOpen, FilePenLine, Play, Plus, Presentation, Replace, Tags } from 'lucide-react'
import type { Source } from '../../api/client'
import { roleNames } from '../evidence/QuotePanel'
import UploadQueue from './UploadQueue'
import { useCommand, useMaterials, type PageEdit, type Role } from './materials'

const slots = [
  { role: 'textbook', Icon: BookOpen, label: '定义与原理', code: 'T' },
  { role: 'slides', Icon: Presentation, label: '课堂范围与侧重', code: 'S' },
  { role: 'exercise', Icon: FilePenLine, label: '作业题目与练习依据', code: 'W' },
] as const

type Action =
  | { kind: 'upload'; role: Role; source?: Source }
  | { kind: 'label'; source: Source }

export default function SourceSlots() {
  const { sources, locked, setLearningSetupTrigger, map } = useMaterials()
  const [action, setAction] = useState<Action>()
  const close = () => setAction(undefined)

  // T11: Handler to start learning setup for a textbook
  const handleStartLearning = (source: Source) => {
    setLearningSetupTrigger({
      sourceId: source.id,
      role: source.role as Role,
      revision: map.revision,
      deduplicated: false,
    })
  }
  return (
    <div className="stack">
      <div className="src-slots">
        {slots.map(({ role, Icon, label, code }) => {
          const items = sources.filter(source => source.role === role)
          const name = roleNames[role]
          return (
            <article className="panel src-slot" key={role}>
              <div className="src-role">
                <span className="src-symbol"><Icon aria-hidden size={24} strokeWidth={1.6} /></span>
                <div><h2>{name}</h2><span className="muted">{label}</span></div>
                <span className="src-count">{code} / {String(items.length).padStart(2, '0')}</span>
              </div>
              <div className="src-files">
                {items.length === 0 && <p className="muted">待选择 · {role === 'exercise' ? 'PDF / PPT / Word 或粘贴文本' : 'PDF / PPT / Word'}</p>}
                {items.map(source => (
                  <div className="src-file" key={source.id}>
                    <strong>{source.name}</strong>
                    <div className="src-meta">v{source.version} · {source.kind === 'pdf' ? `${source.page_count} 页${/\.(pptx?|docx?)$/i.test(source.name) ? " · PDF 预览" : ""}` : '粘贴文本'}</div>
                    {!!source.empty_ordinals.length && (
                      <p className="src-warning">第 {source.empty_ordinals.join('、')} 页未提取到文字，查证时请核对原页。</p>
                    )}
                    <div className="row">
                      {source.kind === 'pdf' && (
                        <button className="btn small" disabled={locked || !!action}
                          onClick={() => setAction({ kind: 'label', source })}>
                          <Tags size={15} />改印刷标签
                        </button>
                      )}
                      {/* T11: Start learning setup for textbooks */}
                      {source.role === 'textbook' && (
                        <button className="btn small" disabled={locked || !!action}
                          onClick={() => handleStartLearning(source)}>
                          <Play size={15} />开始学习
                        </button>
                      )}
                      <button className="btn small" disabled={locked || !!action}
                        onClick={() => setAction({ kind: 'upload', source, role })}>
                        <Replace size={15} />替换
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              <button className="btn" disabled={locked || !!action} onClick={() => setAction({ kind: 'upload', role })}>
                <Plus size={17} />添加{name}
              </button>
            </article>
          )
        })}
      </div>
      {action?.kind === 'upload' && <UploadQueue role={action.role} source={action.source} close={close} />}
      {action?.kind === 'label' && <LabelEditor source={action.source} close={close} />}
      <div className="src-footnote muted">
        支持 PDF、PPT / PPTX、DOC / DOCX。Office 需本机 LibreOffice。每份限 10 MiB，转换后最多 100 页。仅上传有权使用的资料，课程内容不代表学校官方。
      </div>
    </div>
  )
}

function LabelEditor({ source, close }: { source: Source; close: () => void }) {
  const { locked, saved, map } = useMaterials()
  const { error, pending, send } = useCommand()
  const [ordinal, setOrdinal] = useState('1')
  const [label, setLabel] = useState('')
  const [confirm, setConfirm] = useState(false)

  async function submit() {
    const path = `/sources/${encodeURIComponent(source.id)}/pages/${Number(ordinal)}`
    const result = await send<PageEdit>(path, { revision: map.revision, printed_label: label.trim() || null }, 'PATCH')
    if (result) {
      saved(`${source.name} · PDF ${ordinal} ${result.printed_label ? `已标为印刷 ${result.printed_label}` : '已清除印刷标签'}。原路线需新建。`)
      close()
    }
  }
  return (
    <form className="panel stack src-editor" onSubmit={event => { event.preventDefault(); void submit() }}>
      <h3>改印刷标签 · {source.name}</h3>
      <div className="row">
        <label>PDF 页序（共 {source.page_count} 页）
          <input type="number" min={1} max={source.page_count} required value={ordinal}
            onChange={event => { setOrdinal(event.target.value); setConfirm(false) }} disabled={pending} />
        </label>
        <label>新印刷标签
          <input value={label} placeholder="如 iv 或 1，留空清除" disabled={pending}
            onChange={event => { setLabel(event.target.value); setConfirm(false) }} />
        </label>
      </div>
      <label className="src-check">
        <input type="checkbox" required checked={confirm} onChange={event => setConfirm(event.target.checked)} />
        确认{label.trim() ? '修改' : '清除'}标签。PDF 页序不变，旧路线将只读，需新建路线。
      </label>
      {error && <div role="alert" className="error">{error}</div>}
      <div className="row">
        <button className="btn primary" disabled={!confirm || locked}>{pending ? '保存中…' : '保存标签'}</button>
        <button type="button" className="btn" disabled={pending} onClick={close}>取消</button>
      </div>
    </form>
  )
}
