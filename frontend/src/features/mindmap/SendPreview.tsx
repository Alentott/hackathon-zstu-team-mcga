import { useEffect, useState } from 'react'
import { STAGE_LABEL, type PreviewView } from './types'

function messages(raw: string): {role: string, content: string}[] | null {
  try {
    const rows = JSON.parse(raw)
    if (!Array.isArray(rows) || rows.length !== 2 ||
      rows[0]?.role !== 'system' || rows[1]?.role !== 'user' ||
      rows.some(row => typeof row.content !== 'string' || !row.content.trim())) return null
    const data = JSON.parse(rows[1].content)
    if (!data || typeof data !== 'object' || Array.isArray(data)) return null
    return rows
  } catch { return null }
}

type Props = {
  preview: PreviewView
  approve: () => void
  reject: () => void
  refresh: () => void
}

export default function SendPreview({preview, approve, reject, refresh}: Props) {
  const deadline = Date.parse(preview.expires_at)
  const [expired, setExpired] = useState(!Number.isFinite(deadline) || deadline <= Date.now())
  useEffect(() => {
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, deadline - Date.now()))
    return () => window.clearTimeout(timer)
  }, [deadline])
  const rows = messages(preview.outbound_preview)
  const ready = rows && preview.consent_token && preview.idempotency_key && !expired
  return (
    <section className="panel stack mm-consent" aria-label="本次发送预览">
      <h2>核对本步外发内容</h2>
      <p>{STAGE_LABEL[preview.stage] || preview.stage} · {preview.provider} · {preview.model}</p>
      <p className="muted">输入上限 {preview.budget.input_cap} 字节，输出上限 {preview.budget.output_cap} Token。
        本任务已调用 {preview.budget.calls_used} / {preview.budget.calls_cap} 次。只授权本次发送。</p>
      {rows?.map(row => <div key={row.role}>
        <h3>{row.role === 'system' ? '01 / 系统提示词' : '02 / 本步完整输入'}</h3>
        <pre tabIndex={0}>{row.content}</pre>
      </div>)}
      {!ready && <p role="alert">{expired ? '本次授权已过期' : '预览不完整'}，请重新预览。</p>}
      <div className="row">
        {ready ? <button className="btn primary" onClick={() => {
          if (deadline <= Date.now()) setExpired(true)
          else approve()
        }}>同意本次发送</button> :
          <button className="btn" onClick={refresh}>重新预览</button>}
        <button className="btn" onClick={reject}>拒绝并取消任务</button>
      </div>
    </section>
  )
}
