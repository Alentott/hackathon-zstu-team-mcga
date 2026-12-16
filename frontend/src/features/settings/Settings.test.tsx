import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { api, post } from '../../api/client'
import Settings from './Settings'

vi.mock('../../api/client', () => ({api: vi.fn(), post: vi.fn()}))

const path = '/settings/models'
const settings = {
  enabled: true, configured: true, has_key: true, base_url: 'https://example.invalid/v1',
  fast_model_id: 'fast', reasoning_model_id: 'reason', review_model_id: 'review', review_enabled: false,
  max_tokens_per_request: 2800, session_daily_limit: 100, global_daily_limit: 1000,
  readonly_fields: [], key_storage: 'memory', status: 'saved', generation_available: true,
  usage: {calls: 2, unknown_calls: 1, input_total: 42, output_total: null, cached_input: 0},
}
const props = {
  compact: false, setCompact: vi.fn(), close: vi.fn(), onChange: vi.fn(),
  canManage: true, available: true,
}
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', {name})
const click = (name: string) => fireEvent.click(button(name))
const change = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), {target: {value}})

async function openService(overrides = {}) {
  vi.mocked(api).mockResolvedValueOnce({...settings, ...overrides})
  render(<Settings {...props}/>)
  click('模型服务')
  await screen.findByText('已保存未验证')
}

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('keeps display preferences and course usage available to visitors without admin calls', async () => {
  vi.mocked(api).mockResolvedValueOnce({totals: {calls: 3}, by_stage: [], recent: []})
  render(<Settings {...props} canManage={false} cid="course"/>)
  expect(screen.queryByText(/模型路由|模型服务|密钥/)).toBeNull()
  expect(screen.queryByRole('region', {name: '连接诊断'})).toBeNull()
  expect(screen.getByText(/每次.*同意/)).toBeTruthy()
  change('默认知识地图视图', 'list')
  expect(props.setCompact).toHaveBeenCalledWith(true)
  click('用量统计')
  expect(await screen.findByText(/模型调用 3 次/)).toBeTruthy()
  expect(api).toHaveBeenCalledTimes(1)
  expect(api).toHaveBeenCalledWith('/courses/course/usage', expect.anything())
  expect(post).not.toHaveBeenCalled()
})

it('shows an offline explanation and empty course state without making requests', () => {
  render(<Settings {...props} available={false} canManage={false}/>)
  expect(screen.getByText(/远程生成不可用/)).toBeTruthy()
  click('用量统计')
  expect(screen.getByText(/打开课程/)).toBeTruthy()
  expect(api).not.toHaveBeenCalled()
})

it('saves only edited fields across sections, respecting environment overrides', async () => {
  await openService({readonly_fields: ['fast_model_id', 'enabled', 'api_key'], key_storage: 'environment'})
  expect(screen.getByLabelText<HTMLInputElement>('启用远程生成').disabled).toBe(true)
  expect(screen.queryByLabelText('新密钥')).toBeNull()
  expect(screen.queryByText('删除密钥')).toBeNull()
  click('模型路由')
  expect(screen.getByLabelText<HTMLInputElement>('快速模型 ID').disabled).toBe(true)
  change('推理模型 ID', 'manual')
  fireEvent.click(screen.getByLabelText('启用独立复核'))
  change('全局每日调用上限（次）', '80')
  change('会话每日调用上限（次）', '5')
  change('会话每日调用上限（次）', '100')
  vi.mocked(api).mockResolvedValueOnce({...settings, reasoning_model_id: 'manual'})
  click('保存设置')
  await screen.findByText(/设置已保存/)
  expect(api).toHaveBeenLastCalledWith(path, {method: 'PUT', body: expect.any(String)})
  expect(JSON.parse(String(vi.mocked(api).mock.lastCall?.[1]?.body))).toEqual({
    reasoning_model_id: 'manual', review_enabled: true, global_daily_limit: 80,
  })
  expect(post).not.toHaveBeenCalled()
  expect(props.onChange).toHaveBeenCalledOnce()
})

it('clears a pending secret on address change, requires re-entry and masks again after saving', async () => {
  await openService()
  expect(screen.getByText(/仅.*内存/)).toBeTruthy()
  const input = screen.getByLabelText<HTMLInputElement>('新密钥')
  expect(input.type).toBe('password')
  change('新密钥', 'fixture')
  click('显示新密钥')
  expect(input.type).toBe('text')
  const base_url = 'https://new.invalid/v1'
  change('Base URL', base_url)
  expect(input.value).toBe('')
  expect(button('保存设置').disabled).toBe(true)
  expect(button('测试连接').disabled).toBe(true)
  change('新密钥', 'replacement')
  vi.mocked(api).mockResolvedValueOnce({...settings, base_url, key_storage: 'system'})
  click('保存设置')
  await screen.findByText(/设置已保存/)
  expect(input.value).toBe('')
  expect(input.type).toBe('password')
  expect(JSON.parse(String(vi.mocked(api).mock.lastCall?.[1]?.body))).toEqual({base_url, api_key: 'replacement'})
  expect(post).not.toHaveBeenCalled()
})

it('offers explicit activation for testing and blocks invalid budgets across sections', async () => {
  await openService({enabled: false, generation_available: false})
  click('测试连接')
  expect(screen.getByText(/将保存设置并启用/)).toBeTruthy()
  click('取消')
  expect(post).not.toHaveBeenCalled()
  expect(button('获取模型列表').disabled).toBe(false)
  click('模型路由')
  change('单次请求预算（Token）', '2801')
  click('模型服务')
  expect(button('保存设置').disabled).toBe(true)
  expect(button('测试连接').disabled).toBe(true)
})

it('saves a draft key and enables generation only after confirmation', async () => {
  await openService({enabled: false, generation_available: false, has_key: false})
  expect(button('测试连接').disabled).toBe(true)
  change('新密钥', 'fixture')
  click('测试连接')
  expect(api).toHaveBeenCalledTimes(1)
  expect(post).not.toHaveBeenCalled()
  vi.mocked(api).mockResolvedValueOnce(settings)
  vi.mocked(post).mockResolvedValueOnce({ok:true, message:'验证完成', settings})
  click('确认测试')
  await screen.findByText('验证完成')
  expect(JSON.parse(String(vi.mocked(api).mock.lastCall?.[1]?.body))).toEqual({enabled:true,api_key:'fixture'})
  expect(post).toHaveBeenCalledTimes(1)
  expect(screen.getByLabelText<HTMLInputElement>('新密钥').value).toBe('')
})

it('never probes when saving fails', async () => {
  await openService({base_url:'https://aistore.hztele.com.cn/v1'})
  click('模型路由')
  expect(screen.getByLabelText<HTMLInputElement>('快速模型 ID').list?.options.length).toBe(8)
  click('模型服务')
  change('新密钥','fixture')
  vi.mocked(api).mockRejectedValueOnce(new Error('save failed'))
  click('测试连接')
  click('确认测试')
  await screen.findByRole('alert')
  expect(post).not.toHaveBeenCalled()
})

it('keeps list discovery separate from explicitly confirmed, billable generation', async () => {
  await openService()
  vi.mocked(post).mockResolvedValueOnce({
    ok: false, code: 'unavailable', message: '列表不可用', models: [], settings,
  })
  click('获取模型列表')
  await screen.findByText(/列表不可用/)
  expect(post).toHaveBeenCalledWith(`${path}/discover`, {})
  click('测试连接')
  expect(screen.getByRole('dialog', {name:'测试模型连接'}).contains(button('确认测试'))).toBe(true)
  expect(screen.getByText(/可能.*计费/)).toBeTruthy()
  click('取消')
  expect(screen.queryByRole('dialog', {name:'测试模型连接'})).toBeNull()
  expect(post).toHaveBeenCalledTimes(1)
  vi.mocked(post).mockResolvedValueOnce({
    ok: true, code: 'ok', message: '测试成功', models: [], settings: {...settings, status: 'verified'},
  })
  click('测试连接')
  click('确认测试')
  await screen.findByText('生成已验证')
  expect(post).toHaveBeenLastCalledWith(`${path}/test`, {confirmed: true})
  expect(post).toHaveBeenCalledTimes(2)
  expect(props.onChange).toHaveBeenCalled()
  click('用量统计')
  expect(screen.getByText(/本次进程/)).toBeTruthy()
  expect(screen.getByText(/用量未知 1 次/)).toBeTruthy()
  expect(screen.getByText(/输出.*未知/)).toBeTruthy()
})

it('exposes discovered IDs as suggestions without requiring a listed ID', async () => {
  await openService()
  vi.mocked(post).mockResolvedValueOnce({
    ok: true, code: 'ok', message: '读取成功', models: ['suggestion'], settings: {...settings, status: 'listed'},
  })
  click('获取模型列表')
  await screen.findByText('列表可用')
  click('模型路由')
  const input = screen.getByLabelText<HTMLInputElement>('快速模型 ID')
  expect(input.list?.options[0]?.value).toBe('suggestion')
  change('快速模型 ID', 'custom')
  expect(input.value).toBe('custom')
})

it('requires confirmation to remove a stored key and refreshes availability', async () => {
  await openService()
  click('删除密钥')
  expect(api).toHaveBeenCalledTimes(1)
  vi.mocked(api).mockResolvedValueOnce({...settings, has_key: false, status: 'unconfigured', key_storage: 'none'})
  click('确认删除')
  await screen.findByText('未配置')
  expect(api).toHaveBeenLastCalledWith(`${path}/key`, {method: 'DELETE'})
  expect(screen.queryByText('删除密钥')).toBeNull()
  expect(props.onChange).toHaveBeenCalledOnce()
})

it('shows a confirmed mismatch once and hides diagnosis from visitors', async () => {
  await openService()
  click('测试连接')
  click('取消')
  expect(post).not.toHaveBeenCalled()
  vi.mocked(post).mockResolvedValueOnce({
    ok: false, code: 'model_mismatch',
    message: '服务已响应，但返回模型未获确认。请核对服务商模型 ID。未启用此映射。',
    models: [], requested_model: 'Qwen3.8-flash', actual_model: 'Qwen3.8-flash-2026',
    match_kind: 'mismatch', finish_reason: 'stop',
    settings: {...settings, status: 'failed'},
  })
  click('测试连接')
  click('确认测试')
  expect(await screen.findByRole('region', {name: '连接诊断'})).toBeTruthy()
  expect(screen.getByText(/返回模型：Qwen3.8-flash-2026/)).toBeTruthy()
  expect(screen.getByText(/请求模型：Qwen3.8-flash/)).toBeTruthy()
  expect(screen.getAllByText(/未启用此映射/).length).toBeGreaterThan(0)
  expect(screen.getByText('验证失败')).toBeTruthy()
  expect(post).toHaveBeenCalledTimes(1)
})

it('drops admin state immediately when permission is revoked', async () => {
  vi.mocked(api).mockResolvedValueOnce(settings)
  const {rerender} = render(<Settings {...props}/>)
  click('模型服务')
  await screen.findByLabelText('新密钥')
  change('新密钥', 'fixture')
  rerender(<Settings {...props} canManage={false}/>)
  expect(screen.queryByText(/模型路由|模型服务|密钥/)).toBeNull()
  expect(screen.queryByDisplayValue('fixture')).toBeNull()
  expect(api).toHaveBeenCalledTimes(1)
})
