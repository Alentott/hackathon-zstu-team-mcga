import { afterEach, expect, it, vi } from 'vitest'
import { api, connect } from './client'

afterEach(() => vi.unstubAllGlobals())
it('does not silently recreate an expired session', async () => {
  const mock = vi.fn().mockResolvedValue(Response.json({ error: {message: 'expired'} }, {status:401}))
  vi.stubGlobal('fetch', mock)
  await expect(api('/courses')).rejects.toMatchObject({ status:401 })
  expect(mock).toHaveBeenCalledTimes(1)
})

it('sends CSRF and preserves an explicit retry key, including on multipart', async () => {
  const mock = vi.fn().mockResolvedValueOnce(Response.json({status:'ok'}))
    .mockResolvedValueOnce(Response.json({csrf_token:'test'}))
    .mockResolvedValueOnce(new Response(null,{status:204}))
  vi.stubGlobal('fetch',mock)
  await connect()
  await api('/courses/c/sources',{method:'POST',body:new FormData(),headers:{'Idempotency-Key':'retry'}})
  const headers = mock.mock.calls[2][1].headers
  expect(headers.get('X-CSRF-Token')).toEqual('test')
  expect(headers.get('Idempotency-Key')).toEqual('retry')
  expect(headers.has('Content-Type')).toBe(false)
})
