import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { api, key, type ConceptMap, type Course, type Source } from '../../api/client'
import type { paths } from '../../api/schema'

export type Role = 'textbook' | 'slides' | 'exercise'
export type Upload = paths['/api/v1/courses/{cid}/sources']['post']['responses'][201]['content']['application/json']
export type PageEdit = paths['/api/v1/courses/{cid}/sources/{sid}/pages/{ordinal}']['patch']['responses'][200]['content']['application/json']
export type Lookup = paths['/api/v1/courses/{cid}/search']['get']['responses'][200]['content']['application/json']
export type Alignment = paths['/api/v1/courses/{cid}/align']['post']['responses'][200]['content']['application/json']
export type Concept = paths['/api/v1/courses/{cid}/concepts']['post']['responses'][201]['content']['application/json']
export type Question = paths['/api/v1/courses/{cid}/questions']['post']['responses'][201]['content']['application/json']

// T11 Learning setup trigger info
export interface LearningSetupTrigger {
  sourceId: string
  role: Role
  revision: number
  deduplicated: boolean
}

export const Materials = createContext<{
  base: string
  course: Course
  sources: Source[]
  map: ConceptMap
  locked: boolean
  begin: () => boolean
  end: () => void
  refresh: () => void
  saved: (message: string, resetLinks?: boolean) => void
  open: (id: string) => void
  // T11: Learning setup trigger
  learningSetupTrigger: LearningSetupTrigger | null
  setLearningSetupTrigger: (trigger: LearningSetupTrigger | null) => void
} | null>(null)

export function useMaterials() {
  const context = useContext(Materials)
  if (!context) throw new Error('缺少课程上下文')
  return context
}

export function message(reason: unknown) {
  const error = reason as { status?: number; code?: string; message?: string }
  if (error?.status === 401) return '会话已过期，请返回首页重新进入。'
  if (error?.status === 403) return '没有操作权限，请确认当前会话与课程归属。'
  if (error?.code?.startsWith('OFFICE_')) return error.message || '文档转换失败，请先另存为 PDF。'
  if (error?.status === 413) return '资料超过上传限制，请按章节拆分后再试。'
  if (error?.status === 415) return '请上传 PDF、PPT、PPTX、DOC 或 DOCX。'
  if (error?.code === 'SOURCE_UNREADABLE') return '无法提取文字，纯扫描件请先识别为文本型 PDF。'
  if (error?.code === 'SOURCE_CORRUPT' || error?.code === 'PDF_CORRUPT') return '文件已损坏，请重新导出 PDF。'
  if (error?.code === 'STALE_REVISION') return '课程版本已变化，正在重新读取。请核对后再提交。'
  return error?.message || '请求失败，请检查网络后重试。'
}

// Each editor owns its retry key. Editing the payload or completing the request
// starts a new intent; re-submitting an unchanged failed request reuses the key.
export function useCommand() {
  const { base, begin, end, refresh } = useMaterials()
  const retry = useRef<{ path: string; body: FormData | string; token: string } | null>(null)
  const active = useRef<AbortController | null>(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  useEffect(() => () => active.current?.abort(), [])

  async function send<T>(path: string, data: object, method: 'POST' | 'PATCH' = 'POST', approvalKey?: string) {
    if (!begin()) return
    const controller = new AbortController()
    active.current = controller
    setPending(true)
    setError('')
    try {
      const body = data instanceof FormData ? data : JSON.stringify(data)
      if (retry.current?.path !== path || retry.current.body !== body) {
        retry.current = { path, body, token: key() }
      }
      const headers: Record<string, string> = { 'Idempotency-Key': approvalKey ?? retry.current.token }
      if (typeof body === 'string') headers['Content-Type'] = 'application/json'
      const result = await api<T>(base + path, {
        method, body, signal: controller.signal, headers,
      })
      if (controller.signal.aborted) return
      retry.current = null
      return result
    } catch (reason) {
      if (controller.signal.aborted) return
      setError(message(reason))
      if ((reason as { status?: number })?.status === 409) refresh()
    } finally {
      active.current = null
      setPending(false)
      end()
    }
  }
  return { error, setError, pending, send }
}
