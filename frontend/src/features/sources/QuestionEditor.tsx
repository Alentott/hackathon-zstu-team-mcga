import { useState } from 'react'
import { Plus, X } from 'lucide-react'
import { useMaterials, useCommand, type Question } from './materials'

const letters = 'ABCDEF'
const layers = { concept: '教材', scope: '课件', practice: '作业' }

export default function QuestionEditor() {
  const { map, course, locked, open, saved } = useMaterials()
  const { pending, send, error, setError } = useCommand()
  const concepts = map.nodes.filter(node => node.layer === 'concept')
  const [chosen, setChosen] = useState('')
  const [prompt, setPrompt] = useState('')
  const [choices, setChoices] = useState(['', ''])
  const [answer, setAnswer] = useState<number>()
  const [evidence, setEvidence] = useState<string[]>([])
  const [explanation, setExplanation] = useState('')
  const [originals, setOriginals] = useState<{ concept: string; id: string; prompt: string }[]>([])
  const [variant, setVariant] = useState('')
  if (course.mode === 'demo') return null
  if (!concepts.length) return <p className="muted">请先在「确认关联」中确认一个知识点，再为它录入练习。</p>

  const concept = chosen || concepts[0].concept_id || concepts[0].id
  const original = originals.find(item => item.id === variant && item.concept === concept)
  const references = new Map<string, string>()
  for (const node of map.nodes) {
    if ((node.concept_id ?? node.id) === concept && node.evidence_id) {
      references.set(node.evidence_id, `${layers[node.layer as keyof typeof layers]} · ${node.label}`)
    }
  }

  async function save() {
    const texts = choices.map(value => value.trim())
    const ids = evidence.filter(id => references.has(id))
    if (!prompt.trim()) return setError('请填写题干。')
    if (original?.prompt === prompt.trim()) return setError('变式题干必须与首题不同。')
    if (texts.some(text => !text) || new Set(texts).size !== texts.length) return setError('每个选项都要填写，且不能重复。')
    if (answer == null) return setError('请选择一个正确项。')
    if (!ids.length) return setError('请勾选至少一条可核验的依据。')
    if (!explanation.trim()) return setError('请填写简短解析。')
    const result = await send<Question>('/questions', {
      revision: map.revision, concept_id: concept, prompt: prompt.trim(),
      choices: texts.map((text, index) => ({ id: letters[index], text })),
      answer_id: letters[answer], evidence_ids: ids,
      explanation: explanation.trim(), variant_of: original?.id ?? null,
    })
    if (!result) return
    if (!original) {
      setOriginals(current => [...current, { concept, id: result.id, prompt: prompt.trim() }])
      setVariant(result.id)
    }
    setPrompt('')
    setChoices(['', ''])
    setAnswer(undefined)
    setExplanation('')
    saved(original ? '变式已保存。请新建路线进行练习。' : '首题已保存。现在可录入同一知识点的不同题干，用于复测。')
  }

  return (
    <form className="src-question stack" onSubmit={event => { event.preventDefault(); void save() }}>
      <div className="src-two">
        <label>已确认知识点
          <select value={concept} disabled={pending} onChange={event => {
            setChosen(event.target.value); setVariant(''); setEvidence([]); setError('')
          }}>
            {concepts.map(node => <option value={node.concept_id || node.id} key={node.id}>{node.label}</option>)}
          </select>
        </label>
        <label>练习类型
          <select value={variant} disabled={pending} onChange={event => setVariant(event.target.value)}>
            <option value="">新建首题</option>
            {originals.filter(item => item.concept === concept).map(item => (
              <option key={item.id} value={item.id}>再建变式 · {item.prompt}</option>
            ))}
          </select>
        </label>
      </div>
      <label>题干
        <textarea value={prompt} rows={3} disabled={pending} onChange={event => setPrompt(event.target.value)}
          placeholder={original ? '输入与首题不同的题干' : '填写一道单选题'} />
      </label>
      <fieldset disabled={pending} className="src-options">
        <legend>选项 · 点选唯一正确项</legend>
        {choices.map((text, index) => (
          <div className="src-choice" key={index}>
            <label className="src-check">
              <input type="radio" name="src-answer" checked={answer === index} onChange={() => setAnswer(index)} />
              {letters[index]}
            </label>
            <input value={text} aria-label={`选项 ${letters[index]}`} onChange={event => {
              setChoices(choices.map((value, i) => i === index ? event.target.value : value))
            }} />
            <button type="button" className="btn small" aria-label={`移除选项 ${letters[index]}`}
              disabled={choices.length <= 2} onClick={() => {
                setChoices(choices.filter((_, i) => i !== index))
                setAnswer(current => current === undefined || current === index ? undefined : current > index ? current - 1 : current)
              }}><X size={16} /></button>
          </div>
        ))}
        <button type="button" className="btn small" disabled={choices.length >= 6}
          onClick={() => setChoices([...choices, ''])}><Plus size={15} />添加选项</button>
      </fieldset>
      <fieldset className="src-options" disabled={pending}>
        <legend>原文依据 · 至少一条</legend>
        {references.size === 0 && <p className="muted">该知识点暂无可核验依据，请先确认资料关联。</p>}
        {[...references].map(([id, label]) => (
          <div className="row" key={id}>
            <label className="src-check">
              <input type="checkbox" checked={evidence.includes(id)} onChange={event => {
                setEvidence(event.target.checked ? [...evidence, id] : evidence.filter(item => item !== id))
              }} />{label}
            </label>
            <button className="btn small" type="button" onClick={() => open(id)}>核对原文</button>
          </div>
        ))}
      </fieldset>
      <label>简短解析
        <textarea rows={2} value={explanation} disabled={pending} onChange={event => setExplanation(event.target.value)} />
      </label>
      {error && <div role="alert" className="error">{error}</div>}
      <div className="row">
        <button className="btn primary" disabled={locked || !references.size}>
          {pending ? '保存中…' : original ? '保存变式' : '保存首题'}
        </button>
        <span className="muted">录入后需新建路线，旧路线只读。</span>
      </div>
    </form>
  )
}
