// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import Sources from './Sources'

const { api, key } = vi.hoisted(() => ({ api: vi.fn(), key: vi.fn() }))
vi.mock('../../api/client', () => ({ api, key }))

const source = {
  id: 's1', name: '教材.pdf', role: 'textbook', kind: 'pdf', version: 1, page_count: 4, empty_ordinals: [2],
}
const map = {
  revision: 2, nodes: [{ id: 'n1', concept_id: 'c1', layer: 'concept', label: '栈', state: 'unseen', evidence_id: 'e1' }],
  edges: [], warnings: [],
}
const course = { id: 'course', title: '数据结构', revision: 2, mode: 'custom' } as const
const button = (name: string) => screen.getByRole('button', { name })
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

async function mount(mode: 'demo' | 'custom' = 'custom') {
  const onChange = vi.fn()
  key.mockImplementation(() => String(key.mock.calls.length))
  api.mockImplementation(async (path: string) => path.endsWith('/map') ? map : { items: [source] })
  render(<Sources course={{ ...course, mode }} onChange={onChange} onStudy={vi.fn()} />)
  await screen.findByText(source.name)
  return onChange
}

afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})

it('hides question editing in demo and identifies incomplete PDF pages', async () => {
  await mount('demo')
  expect(screen.getByText(/第 2 页未提取到文字/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '添加练习' })).toBeNull()
  expect(screen.getByText(/合成示例/)).toBeTruthy()
})

it('retries pasted exercises with unchanged input and idempotency key', async () => {
  const onChange = await mount()
  fireEvent.click(button('添加作业'))
  fireEvent.click(button('粘贴文本'))
  change('作业文本', '依次压入 2、5、8。')
  api.mockRejectedValueOnce(new Error('断网'))
  fireEvent.click(button('确认导入'))
  await screen.findByText(/断网/)
  expect(screen.getByText(source.name)).toBeTruthy()
  api.mockResolvedValueOnce({ source: { ...source, name: '作业' }, revision: 2, deduplicated: true, warnings: [] })
  fireEvent.click(button('重试导入'))
  await screen.findByText(/重复资料未再次导入/)
  const attempts = api.mock.calls.filter(([, init]) => init.method === 'POST').map(([, init]) => init)
  expect(attempts).toHaveLength(2)
  expect(attempts[0].headers['Idempotency-Key']).toBe(attempts[1].headers['Idempotency-Key'])
  expect(attempts[1].body.get('text')).toBe('依次压入 2、5、8。')
  expect(attempts[1].body.has('file')).toBe(false)
  expect(onChange).toHaveBeenCalledOnce()
})

it('only confirms local candidates on explicit acceptance', async () => {
  const onChange = await mount()
  fireEvent.click(button('确认关联'))
  change('章节或主题', '栈')
  const links = [{ span_id: 'e1', kind: 'definition', scope_tag: null }]
  api.mockResolvedValueOnce({ revision: 2, candidates: [{ title: '栈', links, origin: 'rule' }] })
  fireEvent.click(button('查找候选'))
  await screen.findByRole('button', { name: '接受关联' })
  expect(JSON.parse(api.mock.calls[2][1].body)).toEqual({ section: '栈', revision: 2, allow_remote: false })
  expect(onChange).not.toHaveBeenCalled()
  api.mockResolvedValueOnce({ id: 'c1', revision: 3 })
  fireEvent.click(button('接受关联'))
  await waitFor(() => expect(onChange).toHaveBeenCalledOnce())
  expect(JSON.parse(api.mock.calls[3][1].body)).toEqual({ title: '栈', aliases: [], revision: 2, links })
})

it.each(['pdf','ppt','PPTX','doc','docx'])('requires confirmation and sends the revision on %s replacement', async ext => {
  await mount()
  fireEvent.click(button('替换'))
  const file = new File([ext === 'pdf' ? '%PDF-1.7' : 'Office'], '新版.' + ext)
  fireEvent.change(screen.getByLabelText('选择 PDF、PowerPoint 或 Word'), { target: { files: [file] } })
  expect((button('确认导入') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('checkbox', { name: /确认替换/ }))
  api.mockResolvedValueOnce({ source: { ...source, version: 2 }, deduplicated: false, warnings: [], revision: 3 })
  fireEvent.click(button('确认导入'))
  await screen.findByText(/替换完成/)
  const body = api.mock.calls[2][1].body
  expect(body.get('file').name).toBe('新版.' + ext)
  expect(body.get('revision')).toBe('2')
  expect(body.get('replace_id')).toBe('s1')
  expect(body.has('text')).toBe(false)
})

it('sends a printed label independently of the PDF ordinal', async () => {
  await mount()
  fireEvent.click(button('改印刷标签'))
  change('PDF 页序（共 4 页）', '3')
  change('新印刷标签', 'iv')
  fireEvent.click(screen.getByRole('checkbox', { name: /确认修改/ }))
  api.mockResolvedValueOnce({ revision: 3, printed_label: 'iv' })
  fireEvent.click(button('保存标签'))
  await screen.findByText(/PDF 3 已标为印刷 iv/)
  const [path, init] = api.mock.calls[2]
  expect(path).toBe('/courses/course/sources/s1/pages/3')
  expect(init.method).toBe('PATCH')
  expect(JSON.parse(init.body)).toEqual({ revision: 2, printed_label: 'iv' })
})

it('offers a manual search when local alignment has no candidates', async () => {
  await mount()
  fireEvent.click(button('确认关联'))
  change('章节或主题', '操作')
  api.mockResolvedValueOnce({ revision: 2, candidates: [] })
  fireEvent.click(button('查找候选'))
  await screen.findByText(/暂无待确认/)
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '出栈' } })
  api.mockResolvedValueOnce({
    revision: 2,
    items: [{ id: 'e2', role: 'textbook', name: '教材.pdf', version: 1, pdf_page: 3, printed_label: '1', quote: '出栈' }],
  })
  fireEvent.click(button('搜索'))
  fireEvent.click(await screen.findByRole('checkbox', { name: '选用' }))
  change('概念名称', '出栈')
  change('别名（可选）', 'pop，弹出')
  api.mockResolvedValueOnce({ id: 'c2', revision: 3 })
  fireEvent.click(button('确认手工关联'))
  await screen.findByText(/已确认「出栈」/)
  expect(JSON.parse(api.mock.calls[4][1].body)).toEqual({
    revision: 2, title: '出栈', aliases: ['pop', '弹出'], links: [{ span_id: 'e2', kind: 'definition', scope_tag: null }],
  })
})

it('checks required choices and links the next variant to its first question', async () => {
  const onChange = await mount()
  fireEvent.click(button('添加练习'))
  change('题干', '先弹出哪个？')
  fireEvent.click(button('保存首题'))
  expect(screen.getByRole('alert').textContent).toContain('每个选项')
  function fill() {
    change('选项 A', '2')
    change('选项 B', '5')
    fireEvent.click(screen.getByRole('radio', { name: 'B' }))
    change('简短解析', '最后入栈的先弹出。')
  }
  fill()
  fireEvent.click(screen.getByRole('checkbox', { name: '教材 · 栈' }))
  api.mockResolvedValueOnce({ id: 'q1', revision: 3 })
  fireEvent.click(button('保存首题'))
  await waitFor(() => expect((button('保存变式') as HTMLButtonElement).disabled).toBe(false))
  change('题干', '栈顶是什么？')
  fill()
  api.mockResolvedValueOnce({ id: 'q2', revision: 4 })
  fireEvent.click(button('保存变式'))
  await waitFor(() => expect(onChange).toHaveBeenCalledTimes(2))
  const questions = api.mock.calls.filter(([path]) => path.endsWith('/questions')).map(([, init]) => JSON.parse(init.body))
  expect(questions[0].variant_of).toBeNull()
  expect(questions[1]).toMatchObject({ variant_of: 'q1', concept_id: 'c1', evidence_ids: ['e1'], answer_id: 'B' })
})
