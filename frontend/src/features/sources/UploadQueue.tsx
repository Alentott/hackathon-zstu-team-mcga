import { useEffect, useMemo, useRef, useState } from 'react'
import { FileUp } from 'lucide-react'
import type { Source } from '../../api/client'
import { roleNames } from '../evidence/QuotePanel'
import { type Role, type Upload, useCommand, useMaterials } from './materials'

interface Props {
  role: Role
  source?: Source
  close: () => void
}

export default function UploadQueue({ role, source, close }: Props) {
  const { locked, map, saved, setLearningSetupTrigger } = useMaterials()
  const { send, pending, error, setError } = useCommand()
  const [paste, setPaste] = useState(source?.kind === 'text')
  const [text, setText] = useState('')
  const [name, setName] = useState('')
  const [file, setFile] = useState<File>()
  const [confirmed, setConfirmed] = useState(false)
  const [checking, setChecking] = useState(false)
  const reader = useRef<FileReader | null>(null)
  useEffect(() => () => reader.current?.abort(), [])
  const busy = pending || checking
  const revision = source ? map.revision : null
  const body = useMemo(() => {
    const form = new FormData()
    form.set('role', role)
    if (source && revision != null) {
      form.set('replace_id', source.id)
      form.set('revision', String(revision))
    }
    if (paste) {
      form.set('text', text.trim())
      if (name.trim()) form.set('name', name.trim())
    } else if (file) form.set('file', file)
    return form
  }, [role, source, revision, paste, text, name, file])

  async function submit() {
    if (busy || locked || (source && !confirmed)) return
    setError('')
    if (paste && !text.trim()) return setError('请先粘贴作业文本。')
    if (!paste) {
      if (!file) return setError('请先选择一份文件。')
      if (!file.size) return setError('文件为空，请重新选择。')
      if (file.size > 10 * 1024 ** 2) return setError('文件不能超过 10 MiB，请按章节拆分。')
      if (!/\.(pdf|pptx?|docx?)$/i.test(file.name)) return setError('支持 PDF、PPT、PPTX、DOC 和 DOCX。')
      setChecking(true)
      try {
        const header = await new Promise<string>((resolve, reject) => {
          const input = new FileReader()
          reader.current = input
          input.onload = () => resolve(String(input.result))
          input.onerror = input.onabort = () => reject(input.error)
          input.readAsText(file.slice(0, 1024))
        })
        if (/\.pdf$/i.test(file.name) && !header.startsWith('%PDF-')) return setError('PDF 文件头损坏或格式不正确，请重新导出。')
      } catch {
        return setError('无法读取所选文件，请检查本机文件权限。')
      } finally {
        reader.current = null
        setChecking(false)
      }
    }
    const result = await send<Upload>('/sources', body)
    if (!result) return
    const { deduplicated, source: item } = result

    // T11: Trigger learning setup for textbook uploads
    const isTextbook = role === 'textbook' && !source

    if (deduplicated) {
      saved(`${item.name} 已存在，重复资料未再次导入。`)
      // Still trigger learning setup if it's a textbook and was deduplicated
      if (isTextbook) {
        setLearningSetupTrigger({
          sourceId: item.id,
          role,
          revision: result.revision,
          deduplicated: true,
        })
      }
    } else {
      const action = source ? '替换完成，关联需重审，原路线需新建。' : '导入完成，已有路线需新建。'
      saved(`${item.name} · ${action}${item.empty_ordinals.length ? '部分页缺少文字，请核对页序。' : ''}`, !!source)

      // T11: Trigger learning setup for new textbook uploads
      if (isTextbook) {
        setLearningSetupTrigger({
          sourceId: item.id,
          role,
          revision: result.revision,
          deduplicated: false,
        })
      }
    }
    close()
  }

  return (
    <form className="panel stack src-editor" onSubmit={event => { event.preventDefault(); void submit() }}>
      <div className="row">
        <h3>{source ? `替换${roleNames[role]} · ${source.name}` : `添加${roleNames[role]}`}</h3>
        {role === 'exercise' && [false, true].map(value => (
          <button type="button" key={String(value)} className={`btn small${paste === value ? ' dark' : ''}`}
            aria-pressed={paste === value} disabled={busy}
            onClick={() => { setPaste(value); setError(''); setConfirmed(false) }}>
            {value ? '粘贴文本' : '上传文件'}
          </button>
        ))}
      </div>
      <div hidden={!paste}>
        <div className="stack">
          <label>作业名称（可选）<input value={name} disabled={busy} onChange={event => setName(event.target.value)} /></label>
          <label>作业文本
            <textarea rows={5} disabled={busy} value={text} placeholder="粘贴原始题目与条件"
              onChange={event => { setText(event.target.value); setError(''); setConfirmed(false) }} />
          </label>
        </div>
      </div>
      <div hidden={paste}>
        <label>选择 PDF、PowerPoint 或 Word
          <input type="file" accept="application/pdf,.pdf,.ppt,.pptx,.doc,.docx" disabled={busy} onChange={event => {
            setFile(event.target.files?.[0]); setError(''); setConfirmed(false)
          }} />
        </label>
        {file && /\.(pptx?|docx?)$/i.test(file.name) && (
          <p className="muted">仅导入可信文档。Office 文件用本机 LibreOffice 转为 PDF，保留预览和提取的文字。页码按转换结果显示，排版可能变化。</p>
        )}
        {file && <span className="src-meta">{file.name} · {Math.ceil(file.size / 1024).toLocaleString()} KB</span>}
      </div>
      {source && (
        <label className="src-check">
          <input type="checkbox" checked={confirmed} required disabled={busy}
            onChange={event => setConfirmed(event.target.checked)} />
          确认替换 v{source.version}，旧关联需重审，原路线将只读，需新建路线。
        </label>
      )}
      {error && <div role="alert" className="error">导入失败 · {error}</div>}
      <div className="row">
        <button className="btn primary" disabled={locked || busy || (!!source && !confirmed)}>
          <FileUp size={17} />{busy ? '处理中…' : error ? '重试导入' : '确认导入'}
        </button>
        <button className="btn" type="button" onClick={close} disabled={busy}>取消</button>
        <span className="muted" role="status">
          {checking ? '校验中…' : pending ? '上传与解析中，等待服务器确认…' : (paste ? text.trim() : file) ? '待校验' : '待选择'}
        </span>
      </div>
    </form>
  )
}
