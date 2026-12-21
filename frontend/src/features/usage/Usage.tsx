import {useEffect, useState} from 'react'
import {api, type Usage as UsageData} from '../../api/client'

const stages: Record<string,string> = {
  chat:'课程对话', align:'资料对齐', rewrite:'检索改写', explain:'短讲', complex:'复杂讲解', review:'独立复核',
}
const reasons: Record<string,string> = {
  course_chat:'课程问答', comparison:'比较或多前提问题', short_explanation:'单项讲解', alignment:'匹配教材与课件',
}
const failures: Record<string,string> = {
  timeout:'请求超时', rate_limited:'请求过于频繁', unavailable:'服务不可用',
  auth_error:'认证失败', forbidden:'无访问权限', model_unavailable:'模型不可用', quota:'额度不足',
  protocol_error:'返回格式异常', business_error:'服务商返回错误', empty_content:'返回内容为空',
  truncated:'输出被截断', rejected:'内容未通过核验', model_mismatch:'返回模型与请求不符',
  model_insufficient:'模型判断依据不足',
  reasoning_only:'仅返回推理信息，缺少最终正文',
  incomplete:'生成未完成', stale_revision:'资料已更新，结果已丢弃', configuration_changed:'配置已更改，结果已丢弃',
}

function Tokens({data}:{data:Pick<UsageData['totals'],'input_total'|'cached_input'|'output_total'>}) {
  return <p>输入 {data.input_total??'未知'}（含供应商缓存命中 {data.cached_input??'未知'}） · 输出 {data.output_total??'未知'} Token</p>
}

function Counts({data}:{data:UsageData['totals']}) {
  return <div>
    <b>模型调用 {data.calls} 次</b>
    {data.unknown_calls>0&&<p className="muted">用量未知 {data.unknown_calls} 次
      {data.unknown_calls<data.calls?'，下方仅统计已知用量':'，无法汇总 Token'}</p>}
    {data.calls>data.unknown_calls&&<Tokens data={data}/>}
  </div>
}

function Attempt({call}:{call:UsageData['recent'][number]}) {
  const succeeded=call.status==='ok'
  const pending=call.status==='pending'
  return <article>
    <h3>{stages[call.stage]??call.stage} · {call.model}</h3>
    <p>
      <strong className={succeeded||pending?undefined:'error'}>
        {pending?'结果尚未确认':succeeded?'调用成功':`调用失败：${failures[call.status]??'其他错误'}`}
      </strong>
      {!pending&&` · ${call.latency_ms} ms`}
      {reasons[call.route_reason]&&` · ${reasons[call.route_reason]}`}
    </p>
    {call.usage_state==='known'?<Tokens data={call}/>:<p>用量未知</p>}
    {call.provider_request_id&&<p className="muted">供应商请求摘要：<code>{call.provider_request_id}</code></p>}
  </article>
}

export default function Usage({cid}:{cid:string}) {
  const [data,setData]=useState<UsageData>()
  const [error,setError]=useState('')
  useEffect(()=>{
    const ctrl = new AbortController()
    setData(undefined)
    setError('')
    api<UsageData>(`/courses/${cid}/usage`,{signal:ctrl.signal})
      .then(result=>{if(!ctrl.signal.aborted)setData(result)})
      .catch(e=>{if(!ctrl.signal.aborted)setError(e.message)})
    return ()=>ctrl.abort()
  },[cid])
  if(error)return <p className="error" role="alert">{error}</p>
  if(!data)return <p>正在读取…</p>
  return <>
    <Counts data={data.totals}/>
    {!data.totals.calls&&<p className="note">当前课程没有外部模型调用。</p>}
    <p className="muted">本地检索、判题和应用缓存命中都不调用模型。每次提问是否命中应用缓存，可在问答结果中查看。</p>
    <p className="muted">调用次数含失败尝试。供应商缓存命中仍需请求模型，命中量已包含在输入中。计价规则尚未核实，仅展示用量。</p>
    {data.by_stage.length>0&&<h2>分阶段用量</h2>}
    {data.by_stage.map(s=><section key={s.stage} className="panel">
      <h3>{stages[s.stage]??s.stage}</h3>
      <Counts data={s}/>
    </section>)}
    {data.recent.length>0&&<h2>最近 {data.recent.length} 次调用</h2>}
    {data.recent.map((call,i)=><Attempt key={i} call={call}/>)}
  </>
}
