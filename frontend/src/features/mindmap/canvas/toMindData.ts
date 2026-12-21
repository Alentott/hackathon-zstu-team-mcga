import type { MapNode, MapSnapshot } from '../types'

export interface MindNode {
  id: string
  topic: string
  expanded?: boolean
  children?: MindNode[]
}

export interface MindData {
  nodeData: MindNode
}

/** Project a domain snapshot into a fresh Mind Elixir tree. Never copy engine or model extras. */
export function toMindData(snapshot: MapSnapshot, collapsed: Set<string> = new Set()): MindData {
  const nodes = new Map(snapshot.nodes.map(node => [node.id, node]))
  const children = new Map<string, MapNode[]>()
  for (const node of snapshot.nodes) {
    if (!node.parent_id) continue
    const list = children.get(node.parent_id) ?? []
    list.push(node)
    children.set(node.parent_id, list)
  }
  const walk = (id: string, depth: number): MindNode => {
    const node = nodes.get(id)
    if (!node) return { id, topic: '', children: [] }
    const kids = (children.get(id) ?? []).map(child => walk(child.id, depth + 1))
    return {
      id: node.id,
      topic: String(node.title ?? ''),
      expanded: !collapsed.has(node.id),
      children: kids,
    }
  }
  return { nodeData: walk(snapshot.root_id, 0) }
}

export function defaultCollapsed(snapshot: MapSnapshot): Set<string> {
  const depth = new Map<string, number>([[snapshot.root_id, 0]])
  const pending = [snapshot.root_id]
  while (pending.length) {
    const id = pending.shift()!
    const next = (depth.get(id) ?? 0) + 1
    for (const node of snapshot.nodes) {
      if (node.parent_id === id && !depth.has(node.id)) {
        depth.set(node.id, next)
        pending.push(node.id)
      }
    }
  }
  return new Set(snapshot.nodes.filter(node => (depth.get(node.id) ?? 0) >= 2).map(node => node.id))
}

export function ancestorIds(snapshot: MapSnapshot, id: string): string[] {
  const byId = new Map(snapshot.nodes.map(node => [node.id, node]))
  const found: string[] = []
  let current = byId.get(id)?.parent_id ?? null
  while (current) {
    found.push(current)
    current = byId.get(current)?.parent_id ?? null
  }
  return found
}

export function searchNodes(snapshot: MapSnapshot, query: string): MapNode[] {
  const key = query.trim().toLowerCase()
  if (!key) return []
  return snapshot.nodes.filter(node =>
    node.title.toLowerCase().includes(key) || node.summary.toLowerCase().includes(key))
}
