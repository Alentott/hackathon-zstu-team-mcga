import { useEffect, useState } from 'react'
import { Eye, EyeOff } from 'lucide-react'
import Modal from '../../components/Modal'
import { api, post } from '../../api/client'
import type { components } from '../../api/schema'
import type { Section } from './Settings'

type ModelSettings = components['schemas']['ModelSettings']
type ModelUpdate = components['schemas']['ModelUpdate']
type ProbeResult = components['schemas']['ProbeResult']
type Action = 'save' | 'delete' | 'discover' | 'test'
type PanelProps = { section: Section, onChange: () => void }

const path = '/settings/models'
const aiStoreModels = [
  'Qwen3.8-flash', 'qwen3.7-plus', 'Deepseek-v4.1-flash', 'Deepseek-v4.1-flash-1017',
  'qwen3.6-flash', 'qwen3.6-plus', 'qwen3.7-max', 'Qwen3.8-max',
]
const statuses = {
  unconfigured: '未配置', saved: '已保存未验证', listed: '列表可用',
  verified: '生成已验证', failed: '验证失败',
}
const storage = {
  none: '优先使用系统凭据库；不可用时仅保存在本次进程内存中。',
  system: '密钥已保存在系统凭据库中。',
  memory: '密钥仅保存在本次进程内存中，重启服务后需要重新输入。',
  environment: '密钥由环境变量提供，不能在此修改或删除。',
}
const models = [
  ['fast_model_id', '快速模型 ID', '短讲、对齐与检索改写'],
  ['reasoning_model_id', '推理模型 ID', '多前提与复杂讲解'],
  ['review_model_id', '复核模型 ID', '仅在必要且预算允许时使用'],
] as const
const limits = [
  ['max_tokens_per_request', '单次请求预算（Token）'],
  ['session_daily_limit', '会话每日调用上限（次）'],
  ['global_daily_limit', '全局每日调用上限（次）'],
] as const
const matches = {
  exact: '精确匹配', approved_alias: '已核准别名', mismatch: '未启用此映射', unknown: '未提供',
}

function shown(value?: string | null) {
  return value || '未提供'
}

function ProbeDiagnosis({probe}: {probe: ProbeResult}) {
  return <section className="note stack" aria-label="连接诊断">
    <p>请求模型：{shown(probe.requested_model)}</p>
    <p>返回模型：{shown(probe.actual_model)}</p>
    <p>校验结果：{matches[probe.match_kind || 'unknown']}</p>
    <p>结束原因：{shown(probe.finish_reason)}</p>
    {probe.match_kind === 'mismatch' && <p>请核对服务商模型 ID。真实映射待确认，不会按名称相似自动通过。</p>}
    {probe.match_kind === 'approved_alias' && <p>已核准别名。请求名和返回名都保留；身份一致仍须通过结束原因和正文检查。</p>}
  </section>
}

function TestUsage({usage}: {usage: ModelSettings['usage']}) {
  return <section className="settings-usage stack">
    <h3>连接测试 · {usage.calls} 次</h3>
    <p className="muted">仅统计本次进程中手动确认的生成测试，与课程用量分开记录，重启后清零。</p>
    {usage.unknown_calls > 0 && <p className="note">用量未知 {usage.unknown_calls} 次，以下为已知小计。</p>}
    <p>输入 {usage.input_total ?? '未知'}（其中命中 {usage.cached_input ?? '未知'}） · 输出 {usage.output_total ?? '未知'} Token</p>
  </section>
}

export default function ModelPanel({section, onChange}: PanelProps) {
  const [settings, setSettings] = useState<ModelSettings>()
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const ctrl = new AbortController()
    api<ModelSettings>(path, {signal: ctrl.signal}).then(result => {
      if (!ctrl.signal.aborted) setSettings(result)
    }).catch(() => {
      if (!ctrl.signal.aborted) setFailed(true)
    })
    return () => ctrl.abort()
  }, [retry])

  if (!settings) {
    if (section === '常规') return null
    return failed ? <div className="row">
      <p className="error" role="alert">无法读取本机模型设置。</p>
      <button className="btn small" onClick={() => {setFailed(false); setRetry(n => n + 1)}}>重新读取</button>
    </div> : <p role="status">正在读取本机模型设置…</p>
  }
  return <Editor section={section} onChange={onChange} settings={settings} update={setSettings}/>
}

function Editor({section, onChange, settings, update}: PanelProps & {
  settings: ModelSettings, update: (settings: ModelSettings) => void
}) {
  const [changes, setChanges] = useState<ModelUpdate>({})
  const [secret, setSecret] = useState('')
  const [visible, setVisible] = useState(false)
  const [suggestions, setSuggestions] = useState<string[]>([])
  const [pending, setPending] = useState<Action>()
  const [notice, setNotice] = useState<{ok: boolean, message: string}>()
  const [diagnosis, setDiagnosis] = useState<ProbeResult>()

  // Preserve the draft between sections, but never return to a revealed secret.
  useEffect(() => {setVisible(false); setNotice(undefined)}, [section])
  if (section === '常规') return null
  if (section === '用量统计') return <TestUsage usage={settings.usage}/>

  const locked = (key: keyof ModelUpdate) => settings.readonly_fields.includes(key)
  const keyLocked = locked('api_key') || settings.key_storage === 'environment'
  const addressChanged = changes.base_url != null
  const dirty = Object.keys(changes).length > 0 || !!secret.trim()
  const needsKey = addressChanged && !secret.trim()
  const invalidLimit = limits.some(([key]) => {
    const value = changes[key]
    return value != null && (!Number.isSafeInteger(value) || value < 1 ||
      value > (key === 'max_tokens_per_request' ? 2800 : 100000000))
  })
  const missingModel = models.some(([key]) => changes[key]?.trim() === '')
  const endpoint = (changes.base_url ?? settings.base_url).trim()
  const enabled = changes.enabled ?? settings.enabled
  const saveFirst = dirty || !enabled
  const testBlock = needsKey || (!settings.has_key && !secret.trim())
    ? '请先填写此地址对应的新密钥。'
    : !enabled && locked('enabled') ? '远程生成被环境配置关闭，请在服务端开启。'
    : invalidLimit || missingModel || !endpoint ? '请检查地址、模型 ID 和限额。'
    : !saveFirst && !settings.generation_available ? '当前配置不可用，请检查模型和额度。' : ''
  const modelOptions = endpoint.replace(/\/+$/, '') === 'https://aistore.hztele.com.cn/v1'
    ? Array.from(new Set([...suggestions, ...aiStoreModels])) : suggestions

  function edit<K extends keyof ModelUpdate & keyof ModelSettings>(key: K, value: ModelSettings[K]) {
    if (locked(key)) return
    setNotice(undefined)
    const next = {...changes}
    if (value === settings[key]) delete next[key]
    else Object.assign(next, {[key]: value})
    setChanges(next)
    if (key === 'base_url') {
      setSecret('')
      setVisible(false)
    }
  }

  function resetDraft() {
    setSecret('')
    setVisible(false)
    setChanges({})
    setNotice(undefined)
  }

  async function run(action: Action) {
    if (pending) return
    setPending(action)
    setNotice(undefined)
    setDiagnosis(undefined)
    setVisible(false)
    try {
      if (action === 'save' || (action === 'test' && saveFirst)) {
        const body: ModelUpdate = {...changes}
        if (action === 'test' && !settings.enabled) body.enabled = true
        if (action === 'test' && settings.enabled) delete body.enabled
        if (!keyLocked && secret.trim()) body.api_key = secret.trim()
        const saved = await api<ModelSettings>(path, {method: 'PUT', body: JSON.stringify(body)})
        update(saved)
        if (addressChanged || body.api_key) setSuggestions([])
        resetDraft()
        if (action === 'test' && !saved.generation_available) {
          setNotice({ok: false, message: '已保存，但服务未就绪。请检查密钥和调用额度，未发送测试。'})
          onChange()
          return
        }
      }
      if (action === 'save') {
        setNotice({ok: true, message: '设置已保存，未向服务商发送请求。'})
      } else if (action === 'delete') {
        update(await api<ModelSettings>(`${path}/key`, {method: 'DELETE'}))
        setSuggestions([])
        setNotice({ok: true, message: '密钥已删除。'})
      } else {
        const result = await post<ProbeResult>(`${path}/${action}`, action === 'test' ? {confirmed: true} : {})
        update(result.settings)
        if (action === 'discover') setSuggestions(result.ok ? result.models : [])
        if (action === 'test') setDiagnosis(result)
        setNotice({ok: result.ok, message: result.message})
      }
      onChange()
    } catch {
      setNotice({ok: false, message: action === 'save'
        ? '保存失败，请检查地址、模型 ID 和限额后重试。'
        : '操作未能确认，请重新打开设置核对状态。'})
    } finally {
      setPending(undefined)
    }
  }

  function toggle(key: 'enabled' | 'review_enabled', label: string) {
    return <div className="row spread">
      <label className="settings-check">
        <input type="checkbox" disabled={locked(key)} checked={changes[key] ?? settings[key]}
          onChange={e => edit(key, e.target.checked)}/>{label}
      </label>
      {locked(key) && <span className="tag">环境只读</span>}
    </div>
  }

  return <div className="settings-editor stack" aria-busy={!!pending}>
    <div className="settings-state row spread">
      <span className="tag">{statuses[settings.status]}</span>
      <span className="muted">{settings.generation_available ? '远程生成可用' : '远程生成不可用'}</span>
    </div>
    <fieldset className="stack" disabled={!!pending}>
      {section === '模型服务' ? <>
        {toggle('enabled', '启用远程生成')}
        <p className="muted">启用不代表同意外发学习资料。保存只更新本机配置，不调用模型。</p>
        <label>Base URL
          <input type="url" aria-label="Base URL" autoComplete="off" spellCheck={false}
            disabled={locked('base_url') || keyLocked} value={changes.base_url ?? settings.base_url}
            onChange={e => edit('base_url', e.target.value)}/>
          {(locked('base_url') || keyLocked) && <span className="muted">环境只读 · 地址与密钥绑定</span>}
        </label>
        {!keyLocked && <div>
          <label htmlFor="settings-secret">新密钥</label>
          <div className="settings-secret">
            <input id="settings-secret" type={visible ? 'text' : 'password'} autoComplete="off"
              spellCheck={false} autoCapitalize="none" value={secret}
              placeholder={settings.has_key && !addressChanged ? '已设置，留空则不变' : '输入此地址对应的密钥'}
              onChange={e => {setSecret(e.target.value); setNotice(undefined)}}/>
            <button className="icon" aria-label={visible ? '隐藏新密钥' : '显示新密钥'}
              onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={18}/> : <Eye size={18}/>}</button>
          </div>
        </div>}
        {needsKey && <p className="error" role="alert">更换地址后，请重新输入对应密钥。</p>}
        <p className={settings.key_storage === 'memory' ? 'note' : 'muted'}>{storage[settings.key_storage]}</p>
      </> : <>
        <p className="muted">可直接填写模型 ID。获取列表后也可从建议中选择，列表不可用不影响手填。</p>
        <datalist id="settings-model-ids">
          {modelOptions.map(id => <option key={id} value={id}/>)}
        </datalist>
        {models.map(([key, label, hint]) => <div key={key}>
          <label>{label}
            <input list="settings-model-ids" spellCheck={false} autoComplete="off" disabled={locked(key)}
              value={changes[key] ?? settings[key]} onChange={e => edit(key, e.target.value)}/>
          </label>
          <p className="muted">{locked(key) && '环境只读 · '}{hint}</p>
        </div>)}
        {toggle('review_enabled', '启用独立复核')}
        <div className="settings-limits">
          {limits.map(([key, label]) => <div key={key}>
            <label>{label}
              <input type="number" min={1} max={key === 'max_tokens_per_request' ? 2800 : 100000000} step={1} disabled={locked(key)}
                value={Number.isNaN(changes[key]) ? '' : changes[key] ?? settings[key]}
                onChange={e => edit(key, e.target.valueAsNumber)}/>
            </label>
            {locked(key) && <span className="muted">环境只读</span>}
          </div>)}
        </div>
        <p className="muted">单次预算包含预估输入与输出。每日调用次数按 UTC 日期重置。</p>
      </>}
    </fieldset>
    {invalidLimit && <p className="error" role="alert">请在模型路由中填写正整数限额，单次预算不超过 2800 Token，每日不超过一亿次。</p>}
    {missingModel && <p className="error" role="alert">请在模型路由中填写模型 ID。</p>}
    {notice && <p role={notice.ok ? 'status' : 'alert'} className={notice.ok ? 'note' : 'error'}>{notice.message}</p>}
    {section === '模型服务' && diagnosis?.match_kind && <ProbeDiagnosis probe={diagnosis}/>}
    <div className="row">
      <button className="btn primary" disabled={!!pending || !dirty || needsKey || invalidLimit || missingModel || changes.base_url?.trim() === ''}
        onClick={() => run('save')}>{pending === 'save' ? '保存中…' : '保存设置'}</button>
      {dirty && <button className="text-btn" disabled={!!pending} onClick={resetDraft}>放弃更改</button>}
    </div>
    {section === '模型服务' && <ServiceActions pending={pending} run={run}
      key={JSON.stringify([changes, !!secret.trim()])} endpoint={endpoint} saveFirst={saveFirst}
      canDelete={!keyLocked && settings.has_key} dirty={dirty} hasKey={settings.has_key} testBlock={testBlock}/>}
  </div>
}

function ServiceActions({pending, run, dirty, hasKey, canDelete, testBlock, endpoint, saveFirst}: {
  pending?: Action, run: (action: Action) => void, dirty: boolean, hasKey: boolean, canDelete: boolean,
  testBlock: string, endpoint: string, saveFirst: boolean
}) {
  const [confirm, setConfirm] = useState<'test' | 'delete'>()
  const disabled = !!pending || dirty || !hasKey

  return <div className="settings-actions stack">
    <p className="muted">{dirty ? '测试连接可一并保存设置。单独获取模型列表前请先保存。'
      : '获取列表会访问服务商，不生成内容。列表不可用时仍可手填模型并单独测试。'}</p>
    {testBlock && <p className="muted">{testBlock}</p>}
    {confirm && !pending && (confirm === 'test' ? !testBlock : !disabled) && <Modal
      title={confirm === 'test' ? '测试模型连接' : '删除本机密钥'} close={() => setConfirm(undefined)}>
      <p>{confirm === 'test'
        ? `${saveFirst ? '将保存设置并启用远程生成。' : ''}将向 ${endpoint} 发送一次固定短问题，不含个人资料或课件，可能产生计费。是否继续？`
        : '确定删除本机保存的密钥？删除后远程生成将不可用，本地学习不受影响。'}</p>
      <div className="row">
        <button className="btn" onClick={() => setConfirm(undefined)}>取消</button>
        <button className="btn dark" onClick={() => {setConfirm(undefined); run(confirm)}}>
          {confirm === 'test' ? '确认测试' : '确认删除'}
        </button>
      </div>
    </Modal>}
    <div className="row">
      <button className="btn" disabled={disabled} onClick={() => run('discover')}>
        {pending === 'discover' ? '正在获取…' : '获取模型列表'}
      </button>
      <button type="button" className="btn primary" disabled={!!pending || !!testBlock} onClick={() => setConfirm('test')}>
        {pending === 'test' ? '测试中…' : '测试连接'}
      </button>
      {canDelete && <button className="text-btn error" disabled={disabled} onClick={() => setConfirm('delete')}>删除密钥</button>}
    </div>
  </div>
}
