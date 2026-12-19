import { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, RotateCcw } from 'lucide-react'
import type { PDFDocumentLoadingTask, PDFDocumentProxy, PDFPageProxy, RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { api } from '../../api/client'
import { locateQuote, type PieceRange } from './highlight'

interface Props {
  cid: string
  sourceId: string
  initialPage: number
  /** Quotes that should be highlighted on their page; failures degrade to a note. */
  quotes?: string[]
}

export default function PdfPage(props: Props) {
  const [attempt, setAttempt] = useState(0)
  return <Viewer {...props} key={attempt} retry={() => setAttempt(attempt + 1)} />
}

function Viewer({ cid, sourceId, initialPage, quotes = [], retry }: Props & { retry: () => void }) {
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
        <CanvasPage key={page} doc={doc} page={page} quotes={page === initialPage ? quotes : []} onError={setError} />
      ) : <p role="status" className="ev-message">正在读取 PDF…</p>}
    </section>
  )
}

interface Overlay { left: number; top: number; width: number; height: number }

type Viewport = ReturnType<PDFPageProxy['getViewport']>
type PageItem = Awaited<ReturnType<PDFPageProxy['getTextContent']>>['items'][number]

function itemBox(item: PageItem, range: PieceRange, viewport: Viewport): Overlay | null {
  // TextItem has no glyph advances. Never extrapolate a substring's width
  // or draw just the remaining lines of a partially located quote.
  if (!('str' in item) || range.from !== 0 || range.to !== item.str.length || viewport.rotation !== 0) return null
  const [a, b, c, d, x, y] = item.transform
  if (!(a > 0 && d > 0) || b !== 0 || c !== 0 || item.dir === 'ttb') return null
  const [left, top] = viewport.convertToViewportPoint(x, y + item.height)
  const [right, bottom] = viewport.convertToViewportPoint(x + item.width, y)
  const { width, height } = viewport
  if (!(0 <= left && left < right && right <= width && 0 <= top && top < bottom && bottom <= height)) return null
  return {
    left: left / width * 100, top: top / height * 100,
    width: (right - left) / width * 100, height: (bottom - top) / height * 100,
  }
}

function CanvasPage({ doc, page, quotes, onError }: {
  doc: PDFDocumentProxy
  page: number
  quotes: string[]
  onError: (error: string) => void
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [ready, setReady] = useState(false)
  const [overlays, setOverlays] = useState({ shown: [] as Overlay[], missed: 0, ambiguous: false })
  useEffect(() => {
    const target = canvas.current!
    let disposed = false
    let render: RenderTask | undefined
    async function draw() {
      const sheet = await doc.getPage(page)
      if (disposed) return
      const base = sheet.getViewport({ scale: 1 })
      const { width, height } = base
      const scale = Math.min(1600 / width, 2400 / height)
      const viewport = sheet.getViewport({ scale })
      target.width = Math.ceil(viewport.width)
      target.height = Math.ceil(viewport.height)
      render = sheet.render({ canvas: target, viewport })
      await render.promise
      if (disposed) return
      if (quotes.length) await locate(sheet, base)
      sheet.cleanup()
      setReady(true)
    }
    // Highlighting must never take the page (or the drawer) down: any failure
    // leaves the rendered page plus the verified quote text visible.
    async function locate(sheet: PDFPageProxy, viewport: Viewport) {
      try {
        const content = await sheet.getTextContent()
        const pieces = content.items.filter(item => 'str' in item)
        const shown: Overlay[] = []
        let missed = 0
        let ambiguous = false
        for (const quote of quotes) {
          const ranges = locateQuote(pieces, quote)
          if (ranges === 'ambiguous') { ambiguous = true; continue }
          const boxes = ranges?.map(range => itemBox(pieces[range.index], range, viewport))
          if (boxes && boxes.every(box => box !== null)) shown.push(...boxes)
          else missed += 1
        }
        if (!disposed) setOverlays({ shown, missed, ambiguous })
      } catch {
        if (!disposed) setOverlays({ shown: [], missed: quotes.length, ambiguous: false })
      }
    }
    void draw().catch(() => { if (!disposed) onError('这一页无法渲染。') })
    return () => {
      disposed = true
      render?.cancel()
      target.width = target.height = 0
    }
  }, [doc, page, quotes, onError])
  return (
    <div className="ev-sheet">
      {!ready && <p role="status">正在渲染第 {page} 页…</p>}
      {ready && overlays.ambiguous && (
        <p className="ev-highlight-note" role="status">本页有多处相同文字，暂未标出具体位置。</p>
      )}
      {ready && overlays.missed > 0 && (
        <p className="ev-highlight-note" role="status">
          {overlays.shown.length === 0
            ? '未能在原页中定位该片段。引用文本、页码与来源均已保留。'
            : `有 ${overlays.missed} 段未能在原页中定位，引用文本、页码与来源均已保留。`}
        </p>
      )}
      <div className="ev-stage">
        <canvas ref={canvas} hidden={!ready} aria-label={`PDF 第 ${page} 页`} />
        {ready && overlays.shown.length > 0 && (
          <div className="ev-highlights" aria-hidden>
            {overlays.shown.map((box, i) => <span key={i} style={{
              left: `${box.left}%`, top: `${box.top}%`, width: `${box.width}%`, height: `${box.height}%`,
            }} />)}
          </div>
        )}
      </div>
    </div>
  )
}
