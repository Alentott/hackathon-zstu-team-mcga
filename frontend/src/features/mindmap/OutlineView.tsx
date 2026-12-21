import { STATUS_LABEL, type MapSnapshot } from './types'

export default function OutlineView({ snapshot, selectedId, onSelect }: {
  snapshot: MapSnapshot
  selectedId?: string
  onSelect: (id: string) => void
}) {
  const children = new Map<string | null, typeof snapshot.nodes>()
  for (const node of snapshot.nodes) {
    const list = children.get(node.parent_id) ?? []
    list.push(node)
    children.set(node.parent_id, list)
  }
  const walk = (parent: string | null, depth: number) => (children.get(parent) ?? []).map(node => (
    <div key={node.id}>
      <button type="button" className={'mm-outline-item' + (selectedId === node.id ? ' active' : '')}
        style={{ paddingLeft: 12 + depth * 16 }} onClick={() => onSelect(node.id)}>
        <span>{node.title}</span>
        <small>{STATUS_LABEL[node.status]}</small>
      </button>
      {walk(node.id, depth + 1)}
    </div>
  ))
  return <div className="mm-outline" role="tree" aria-label="导图清单">{walk(null, 0)}</div>
}
