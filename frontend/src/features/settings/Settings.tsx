import { useState } from 'react'
import Modal from '../../components/Modal'
import Usage from '../usage/Usage'
import ModelPanel from './ModelPanel'
import './settings.css'

type SettingsProps = {
  startModels?: boolean
  compact: boolean
  setCompact: (value: boolean) => void
  close: () => void
  onChange: () => void
  cid?: string
  canManage: boolean
  available: boolean
}

export type Section = '常规' | '模型服务' | '模型路由' | '用量统计'

export default function Settings(props: SettingsProps) {
  return <Modal title="设置" close={props.close}>
    <SettingsBody key={String(props.canManage)} {...props}/>
  </Modal>
}

function SettingsBody({startModels, compact, setCompact, onChange, cid, canManage, available}: SettingsProps) {
  const [section, setSection] = useState<Section>(startModels && canManage?'模型服务':'常规')
  const sections: Section[] = canManage ? ['常规', '模型服务', '模型路由', '用量统计'] : ['常规', '用量统计']

  return <div className="tr-settings stack">
    <div className="settings-nav" role="group" aria-label="设置分类">
      {sections.map(name => <button key={name} aria-pressed={section === name}
        onClick={() => setSection(name)}>{name}</button>)}
    </div>
    {section === '常规' && <>
      <label>默认知识地图视图
        <select value={compact ? 'list' : 'map'} onChange={e => setCompact(e.target.value === 'list')}>
          <option value="map">分层轴测图</option>
          <option value="list">知识点清单</option>
        </select>
      </label>
      <section className="note stack">
        <h3>{available ? '远程生成可用' : '远程生成不可用'}</h3>
        <p>查出处、规则判题和复测默认在本地完成。{available
          ? '每次在线讲解或对齐都需要你明确同意，才会向 AI Store 发送本次问题和必要的资料片段，不发送整本教材。'
          : '仍可使用本地查证和练习，学习资料不会发送给外部模型。'}</p>
      </section>
      <p className="muted">匿名会话有效期为 24 小时，请保留原始资料。可在最近课程中删除课程及其记录。</p>
    </>}
    {section === '用量统计' && <section className="settings-usage stack">
      <h3>当前课程</h3>
      {cid ? <Usage key={cid} cid={cid}/> : <>
        <p>打开课程后，可查看该课程的调用次数、输入输出 Token 和分阶段记录。</p>
        <p className="muted">本地检索、判题和应用缓存命中不计为外部模型调用。供应商缓存命中已包含在输入总量中。</p>
      </>}
    </section>}
    {canManage && <ModelPanel section={section} onChange={onChange}/>}
  </div>
}
