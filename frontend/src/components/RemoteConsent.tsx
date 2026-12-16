import { Send } from 'lucide-react'
import type { components } from '../api/schema'

export type Preview = components['schemas']['RemotePreview']

type Props = {
  preview: Preview
  purpose: '讲解' | '匹配'
  subject: string
  busy: boolean
  approve: ()=>void
  cancel: ()=>void
}

export default function RemoteConsent({preview,purpose,subject,busy,approve,cancel}:Props) {
  return <section className="panel stack" aria-label="确认本次外发">
    <div className="row spread"><h3>在线{purpose} · 仅本次</h3><Send size={17}/></div>
    <p>服务商：<strong>{preview.provider}</strong></p>
    <p>{purpose==='讲解'?'问题':'章节'}：{subject}</p>
    <div className="stack">
      <b className="eyebrow">将发送的资料片段 · {preview.snippets.length}</b>
      {preview.snippets.map((text,i)=><p className="note" key={i}>{text}</p>)}
      {preview.terms?.length ? <p>相关术语：{preview.terms.join('、')}</p> : null}
    </div>
    <p className="muted">仅发送以上内容及必要的片段编号、资料类型。最多调用 {preview.max_calls} 次，可能计费。关闭窗口不会撤回已发请求。</p>
    <div className="row">
      <button type="button" className="btn primary" disabled={busy} onClick={approve}>
        {busy?'正在核验…':`同意本次在线${purpose}`}</button>
      <button type="button" className="btn" disabled={busy} onClick={cancel}>仅用本地结果</button>
    </div>
  </section>
}
