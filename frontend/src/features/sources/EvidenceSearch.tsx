import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, Search } from 'lucide-react'
import { api, type Evidence } from '../../api/client'
import { citation, roleNames } from '../evidence/QuotePanel'
import { message, useMaterials, type Lookup } from './materials'

interface Selection {
  selected: Evidence[]
  toggle: (item: Evidence) => void
}

export default function EvidenceSearch({ selection }: { selection?: Selection }) {
  const { base, map, refresh, open } = useMaterials()
  const [query, setQuery] = useState('')
  const [role, setRole] = useState('')
  const [items, setItems] = useState<Evidence[]>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])

  async function search() {
    if (!query.trim()) return
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    const params = new URLSearchParams({ q: query.trim(), limit: '12' })
    if (role) params.set('role', role)
    setPending(true)
    setError('')
    setItems(undefined)
    try {
      const result = await api<Lookup>(`${base}/search?${params}`, { signal: controller.signal })
      if (controller.signal.aborted) return
      if (result.revision !== map.revision) {
        refresh()
        setError('资料版本已变化，请重新查找。')
      } else setItems(result.items)
    } catch (reason) {
      if (!controller.signal.aborted) setError(message(reason))
    } finally {
      if (!controller.signal.aborted) setPending(false)
    }
  }

  return (
    <div className="stack">
      <form className="src-search" role="search" onSubmit={event => { event.preventDefault(); void search() }}>
        <input type="search" placeholder="输入原文关键词，如「栈」" aria-label="原文关键词" value={query}
          disabled={pending} onChange={event => { setQuery(event.target.value); setItems(undefined) }} />
        <select value={role} onChange={event => { setRole(event.target.value); setItems(undefined) }}
          aria-label="资料类型" disabled={pending}>
          <option value="">全部资料</option>
          {Object.entries(roleNames).map(([value, name]) => <option value={value} key={value}>{name}</option>)}
        </select>
        <button className="btn dark" disabled={pending || !query.trim()}><Search size={16} />搜索</button>
      </form>
      {pending && <div className="muted" role="status">正在查找原文…</div>}
      {error && <div role="alert" className="error">{error}</div>}
      {items?.length === 0 && <div role="status" className="muted">没有找到原文，请缩短关键词或切换资料类型。</div>}
      {items?.map(item => (
        <article className="src-result" key={item.id}>
          <div className="row">
            {selection && (
              <label className="src-check">
                <input type="checkbox" checked={selection.selected.some(entry => entry.id === item.id)}
                  onChange={() => selection.toggle(item)} />选用
              </label>
            )}
            <button className="btn small" onClick={() => open(item.id)}>
              {citation(item)}<ArrowUpRight size={15} />
            </button>
            <span className="src-meta">{item.name} · v{item.version}</span>
          </div>
          <p>{item.quote}</p>
        </article>
      ))}
    </div>
  )
}
