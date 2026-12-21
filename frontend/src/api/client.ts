import type { components } from './schema'

type Models = components['schemas']
export type Course = Models['Course']
export type Source = Models['Source']
export type Evidence = Models['Evidence']
export type ConceptMap = Models['ConceptMap']
export type Run = Models['Run']
export type Current = Models['Current']
export type Report = Models['Report']
export type Answer = Models['AskResult']
export type Usage = Models['Usage']

let csrf = ''
export const key = () => crypto.randomUUID()

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message)
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
  if (init.method && init.method !== 'GET' && path !== '/session') {
    headers.set('X-CSRF-Token', csrf)
    if (init.method === 'POST' && !headers.has('Idempotency-Key')) headers.set('Idempotency-Key', key())
  }
  let response: Response
  try {
    response = await fetch('/api/v1' + path, {...init, headers, cache:'no-store'})
  } catch (e) {
    if (init.signal?.aborted) throw e
    throw new ApiError(0, 'NETWORK', '连接中断，请检查本地服务后重试。')
  }
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}))
    let message = error?.message || '服务暂时不可用，请重试。'
    if (response.status === 401) message = '会话已过期，请刷新页面重新连接。'
    const retry = response.headers.get('Retry-After')
    if (response.status === 429 && retry) message += ` 请在 ${retry} 秒后重试。`
    throw new ApiError(response.status, error?.code, message)
  }
  if (response.status === 204) return undefined as T
  if (response.headers.get('content-type')?.includes('application/pdf')) return await response.blob() as T
  return response.json()
}

export async function connect(signal?: AbortSignal) {
  await api('/health', {signal})
  const session = await api<Models['SessionInfo']>('/session', {method:'POST',signal})
  csrf = session.csrf_token
  return session
}

export function post<T>(path: string, body: object, id: string = key(), signal?: AbortSignal) {
  return api<T>(path, {method:'POST', headers:{'Idempotency-Key':id}, body:JSON.stringify(body), signal})
}

export async function download(path: string, signal?: AbortSignal) {
  const response = await fetch('/api/v1' + path, {signal, cache:'no-store'})
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}))
    throw new ApiError(response.status, error?.code, error?.message || '下载失败')
  }
  const disp = response.headers.get('content-disposition') || ''
  const star = disp.match(/filename\*=UTF-8''([^;]+)/)
  const plain = disp.match(/filename="([^"]+)"/)
  return {
    blob: await response.blob(),
    filename: decodeURIComponent(star?.[1] || plain?.[1] || 'mindmap'),
  }
}
