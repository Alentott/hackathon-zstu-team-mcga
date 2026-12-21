import { useEffect, useRef, useState } from 'react'
import type { MapSnapshot } from '../types'
import { toMindData } from './toMindData'
import './canvas.css'

type Mind = {
  init: (data: unknown) => Promise<Error | undefined>
  destroy: () => void
  scaleFit: () => void
  toCenter: () => void
  scale: (value: number) => void
  scaleVal: number
  refresh: (data?: unknown) => void
  bus: { addListener: (name: string, fn: (...args: unknown[]) => void) => void }
  findEle?: (id: string) => HTMLElement
  selectNode?: (el: HTMLElement) => void
}

interface Props {
  snapshot: MapSnapshot
  selectedId?: string
  collapsedIds: Set<string>
  onSelect: (id: string) => void
  onToggle?: (id: string) => void
}

export default function CanvasAdapter({ snapshot, selectedId, collapsedIds, onSelect, onToggle }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const wrap = useRef<HTMLDivElement>(null)
  const mind = useRef<Mind | null>(null)
  const selectRef = useRef(onSelect)
  const [error, setError] = useState('')
  const [scale, setScale] = useState(100)
  selectRef.current = onSelect

  useEffect(() => {
    const el = host.current
    if (!el) return
    let alive = true
    let observer: ResizeObserver | undefined
    setError('')
    Promise.all([import('mind-elixir'), import('mind-elixir/style.css')]).then(async ([mod]) => {
      if (!alive || !host.current) return
      const MindElixir = (mod as unknown as { default: new (options: object) => Mind }).default
      const instance = new MindElixir({
        el: host.current,
        direction: 1,
        editable: false,
        contextMenu: false,
        toolBar: false,
        keypress: false,
        allowUndo: false,
        overflowHidden: false,
        alignment: 'nodes',
        scaleMin: 0.4,
        scaleMax: 2,
        theme: {
          name: 'TraceReview',
          type: 'light',
          palette: ['#19232e'],
          cssVar: {
            '--main-color': '#fbfaf3',
            '--main-bgcolor': '#19232e',
            '--color': '#19232e',
            '--bgcolor': '#fbfaf3',
            '--selected': '#ffcf00',
            '--accent-color': '#ffcf00',
            '--root-color': '#19232e',
            '--root-bgcolor': '#ffcf00',
            '--root-border-color': '#19232e',
            '--panel-color': '#19232e',
            '--panel-bgcolor': '#fbfaf3',
            '--panel-border-color': '#19232e',
          },
        },
      })
      const result = await instance.init(toMindData(snapshot, collapsedIds))
      if (!alive) {
        instance.destroy()
        return
      }
      if (result instanceof Error) {
        setError('导图画布未能初始化，可改用清单查看。')
        instance.destroy()
        return
      }
      instance.bus.addListener('selectNodes', (nodes: unknown) => {
        const first = Array.isArray(nodes) ? nodes[0] as { id?: string } : nodes as { id?: string }
        if (first?.id) selectRef.current(first.id)
      })
      instance.scaleFit()
      mind.current = instance
      observer = new ResizeObserver(() => { if (alive) instance.scaleFit() })
      observer.observe(host.current)
    }).catch(() => {
      if (alive) setError('导图引擎加载失败，可改用清单查看。')
    })
    return () => {
      alive = false
      observer?.disconnect()
      mind.current?.destroy()
      mind.current = null
    }
  }, [snapshot, collapsedIds])

  useEffect(() => {
    const instance = mind.current
    if (!instance || !selectedId) return
    try {
      const el = instance.findEle?.(selectedId)
      if (el) instance.selectNode?.(el)
    } catch { /* outline remains the keyboard path */ }
  }, [selectedId])

  function zoom(delta: number) {
    const instance = mind.current
    if (!instance) return
    const next = Math.min(2, Math.max(0.4, (instance.scaleVal || 1) + delta))
    instance.scale(next)
    setScale(Math.round(next * 100))
  }

  return (
    <div className="mm-canvas-wrap" ref={wrap}>
      <div className="mm-canvas-tools">
        <button type="button" className="btn small" onClick={() => zoom(-0.1)} aria-label="缩小">−</button>
        <span>{scale}%</span>
        <button type="button" className="btn small" onClick={() => zoom(0.1)} aria-label="放大">+</button>
        <button type="button" className="btn small" onClick={() => { mind.current?.scaleFit(); setScale(100) }}>适配</button>
        <button type="button" className="btn small" onClick={() => mind.current?.toCenter()}>回中心</button>
        <button type="button" className="btn small" disabled={!selectedId} onClick={() => selectedId && onToggle?.(selectedId)}>折叠</button>
        <button type="button" className="btn small" onClick={() => {
          const el = wrap.current
          if (!el) return
          if (document.fullscreenElement) void document.exitFullscreen()
          else void el.requestFullscreen?.()
        }}>全屏</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="mm-canvas" ref={host} role="application" aria-label="思维导图画布" />
      <div className="mm-decor" aria-hidden="true">
        <i className="tl" /><i className="tr" /><i className="bl" /><i className="br" />
      </div>
    </div>
  )
}
