import { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, RotateCcw } from 'lucide-react'
import type { PDFDocumentLoadingTask, PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { api } from '../../api/client'

interface Props {
  cid: string
  sourceId: string
  initialPage: number
}

export default function PdfPage(props: Props) {
  const [attempt, setAttempt] = useState(0)
  return <Viewer {...props} key={attempt} retry={() => setAttempt(attempt + 1)} />
}

function Viewer({ cid, sourceId, initialPage, retry }: Props & { retry: () => void }) {
  const [doc, setDoc] = useState<PDFDocumentProxy>()
  const [page, setPage] = useState(initialPage)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let task: PDFDocumentLoadingTask | undefined
    async function load() {
      const [pdf, blob] = await Promise.all([
        import('pdfjs-dist'),
        api<Blob>(`/courses/${encodeURIComponent(cid)}/sources/${encodeURIComponent(sourceId)}/file`, { signal }),
      ])
      const data = await blob.arrayBuffer()
      if (signal.aborted) return
      pdf.GlobalWorkerOptions.workerSrc = workerUrl
      const assets = new URL('/pdfjs/', window.location.origin).href
      // Pass bytes directly: no persistent URL or second unauthenticated request.
      task = pdf.getDocument({
        data, cMapUrl: assets + 'cmaps/', cMapPacked: true, standardFontDataUrl: assets + 'standard_fonts/',
        wasmUrl: assets + 'wasm/', iccUrl: assets + 'iccs/', isEvalSupported: false,
      })
      const result = await task.promise
      if (!signal.aborted) setDoc(result)
    }
    void load().catch(reason => {
      if (signal.aborted) return
      if (reason?.name === 'PasswordException') setError('原页受密码保护，请改用已解密的授权文件。')
      else if (reason?.name === 'InvalidPDFException') setError('PDF 已损坏，无法显示原页。')
      else setError('无法加载 PDF 原页，请检查网络与访问权限。')
    })
    return () => {
      controller.abort()
      void task?.destroy().catch(() => undefined)
    }
  }, [cid, sourceId])

  return (
    <section className="ev-viewer" aria-label="PDF 原页">
      <div className="ev-toolbar">
        <span className="eyebrow">02 / PDF 原页</span>
        {doc && (
          <div className="row">
            <button className="btn small" aria-label="上一页" disabled={page <= 1}
              onClick={() => setPage(page - 1)}><ChevronLeft size={18} /></button>
            <span aria-live="polite">{page} / {doc.numPages}</span>
            <button className="btn small" aria-label="下一页" disabled={page >= doc.numPages}
              onClick={() => setPage(page + 1)}><ChevronRight size={18} /></button>
            {page !== initialPage && <button className="btn small" onClick={() => setPage(initialPage)}>回到引文</button>}
          </div>
        )}
      </div>
      {error ? (
        <div className="ev-message">
          <p role="alert" className="error">{error} 已保留引文。</p>
          <button className="btn" onClick={retry}><RotateCcw size={16} /> 重试原页</button>
        </div>
      ) : doc ? (
        <CanvasPage key={page} doc={doc} page={page} onError={setError} />
      ) : <p role="status" className="ev-message">正在读取 PDF…</p>}
    </section>
  )
}

function CanvasPage({ doc, page, onError }: {
  doc: PDFDocumentProxy
  page: number
  onError: (error: string) => void
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    const target = canvas.current!
    let disposed = false
    let render: RenderTask | undefined
    async function draw() {
      const sheet = await doc.getPage(page)
      if (disposed) return
      const { width, height } = sheet.getViewport({ scale: 1 })
      const scale = Math.min(1600 / width, 2400 / height)
      const viewport = sheet.getViewport({ scale })
      target.width = Math.ceil(viewport.width)
      target.height = Math.ceil(viewport.height)
      render = sheet.render({ canvas: target, viewport })
      await render.promise
      if (!disposed) {
        sheet.cleanup()
        setReady(true)
      }
    }
    void draw().catch(() => { if (!disposed) onError('这一页无法渲染。') })
    return () => {
      disposed = true
      render?.cancel()
      target.width = target.height = 0
    }
  }, [doc, page, onError])
  return (
    <div className="ev-sheet">
      {!ready && <p role="status">正在渲染第 {page} 页…</p>}
      <canvas ref={canvas} hidden={!ready} aria-label={`PDF 第 ${page} 页`} />
    </div>
  )
}
