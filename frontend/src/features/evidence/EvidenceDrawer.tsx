import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { RotateCcw, X } from 'lucide-react'
import { api, type Evidence } from '../../api/client'
import QuotePanel from './QuotePanel'
import PdfPage from './PdfPage'
import './evidence.css'

interface Props {
  cid: string
  id: string
  onClose: () => void
}

export default function EvidenceDrawer(props: Props) {
  return <Drawer key={JSON.stringify([props.cid, props.id])} {...props} />
}

function Drawer({ cid, id, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useId()
  const [retry, setRetry] = useState(0)
  const [evidence, setEvidence] = useState<Evidence>()
  const [error, setError] = useState('')

  useLayoutEffect(() => {
    const element = dialog.current!
    const trigger = document.activeElement
    if (element.showModal) element.showModal()
    else element.open = true
    element.querySelector('button')?.focus()
    return () => {
      element.close?.()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setError('')
    api<Evidence>(`/courses/${encodeURIComponent(cid)}/evidence/${encodeURIComponent(id)}`, { signal })
      .then(data => { if (!signal.aborted) setEvidence(data) })
      .catch(reason => {
        if (!signal.aborted) setError(reason instanceof Error ? reason.message : '无法读取本条证据。')
      })
    return () => controller.abort()
  }, [cid, id, retry])

  return (
    <dialog className="ev-drawer" ref={dialog} aria-labelledby={heading}
      onCancel={event => { event.preventDefault(); onClose() }}
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          onClose()
        }
      }}
      onClick={event => { if (event.target === event.currentTarget) onClose() }}>
      <div className="ev-inner">
        <header className="ev-header">
          <h2 id={heading}>原文核验</h2>
          <button type="button" className="btn small" onClick={onClose} aria-label="关闭原文">
            <X size={18} aria-hidden /> 关闭
          </button>
        </header>
        {error ? (
          <div className="ev-message">
            <p role="alert" className="error">{error}</p>
            <button className="btn" onClick={() => setRetry(retry + 1)}><RotateCcw size={16} /> 重试</button>
          </div>
        ) : !evidence ? <p className="ev-message" role="status">正在读取原文…</p> : (
          <div className={`ev-content${evidence.pdf_page == null ? ' ev-text' : ''}`}>
            <QuotePanel evidence={evidence} />
            {evidence.pdf_page != null && (
              <PdfPage cid={cid} sourceId={evidence.source_id} initialPage={evidence.pdf_page}
                quotes={[evidence.quote]} />
            )}
          </div>
        )}
      </div>
    </dialog>
  )
}
