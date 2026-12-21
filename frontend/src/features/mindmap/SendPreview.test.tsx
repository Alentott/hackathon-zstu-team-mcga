import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import SendPreview from './SendPreview'

afterEach(cleanup)
const data = {title:'速度', summary:'位移'.repeat(1200)+'末尾', quotes:['原文'], span_ids:['s1']}
function mount(raw: string, ttl = 60000) {
  const callbacks = { approve:vi.fn(), reject:vi.fn(), refresh:vi.fn() }
  const preview = {
    job_id:'job', step_id:'check', stage:'map_check', provider:'test', model:'test',
    snippets:['原文'], derived:[], outbound_preview:raw, consent_token:'token', idempotency_key:'key',
    budget:{input_cap:10000, output_cap:1200, calls_used:2, calls_cap:12},
    expires_at:new Date(Date.now()+ttl).toISOString(),
  }
  render(<SendPreview preview={preview} {...callbacks}/>)
  return callbacks
}
const raw = JSON.stringify([{role:'system',content:'按所给资料复核'}, {role:'user',content:JSON.stringify(data)}])
it('renders complete messages, including the end of the derived text, without sending', () => {
  const {approve,reject} = mount(raw)
  expect(screen.getByText('按所给资料复核')).toBeTruthy()
  expect(screen.getByText(/末尾/).textContent).toBe(JSON.stringify(data))
  fireEvent.click(screen.getByText('拒绝并取消任务'))
  expect(reject).toHaveBeenCalledTimes(1)
  expect(approve).not.toHaveBeenCalled()
})
it.each([[raw,-1], [raw.slice(0,2000),60000], ['[]',60000]] as const)('blocks expired or truncated preview %#', (body, ttl) => {
  const {approve,refresh} = mount(body,ttl)
  expect(screen.queryByText('同意本次发送')).toBeNull()
  fireEvent.click(screen.getByText('重新预览'))
  expect(refresh).toHaveBeenCalledTimes(1)
  expect(approve).not.toHaveBeenCalled()
})
