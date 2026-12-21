import { expect, it } from 'vitest'
import { defaultCollapsed, searchNodes, toMindData } from './toMindData'
import type { MapSnapshot } from '../types'

const snapshot: MapSnapshot = {
  schema_version: 1, mode: 'strict', revision: 1, root_id: 'root', links: [],
  coverage: { selected: 1, processed: 1, filtered: 0, pending: 0 },
  nodes: [
    { id: 'root', parent_id: null, kind: 'group', title: '运动学入门', summary: '', status: 'structural', refs: [] },
    { id: 'g1', parent_id: 'root', kind: 'group', title: '基本概念', summary: '', status: 'structural', refs: [] },
    { id: 'n1', parent_id: 'g1', kind: 'concept', title: '<img src=x onerror=alert(1)>', summary: '位移', status: 'verified', refs: [] },
  ],
}

it('projects a fresh tree and keeps malicious titles as plain text', () => {
  const data = toMindData(snapshot)
  expect(data.nodeData.topic).toBe('运动学入门')
  expect(data.nodeData.children?.[0].children?.[0].topic).toBe('<img src=x onerror=alert(1)>')
  expect(JSON.stringify(data)).not.toContain('dangerouslySetInnerHTML')
  expect(data.nodeData).not.toHaveProperty('parent')
})

it('finds nodes by title for keyboard outline search', () => {
  expect(searchNodes(snapshot, '基本').map(node => node.id)).toEqual(['g1'])
})

it('collapses nodes deeper than the second level by default', () => {
  expect([...defaultCollapsed(snapshot)]).toEqual(['n1'])
  expect(toMindData(snapshot, defaultCollapsed(snapshot)).nodeData.children?.[0].expanded).toBe(true)
})
