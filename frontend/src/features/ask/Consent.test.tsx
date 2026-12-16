import {afterEach, expect, it, vi} from 'vitest'
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react'
import type {Answer} from '../../api/client'
import Ask from './Ask'

const local:Answer = {
  request_id:'x',status:'quoted',evidence:[],claims:[],cache:'bypass',route_reason:'local_only',
  notice:'本地结果',usage:{calls:0,input_total:0,cached_input:0,output_total:0,usage_state:'known'},
  remote_preview:{provider:'AI Store',token:'preview',snippets:['只发这一段'],max_calls:2,idempotency_key:'one'}
}
afterEach(()=>{ cleanup();vi.unstubAllGlobals() })

it('keeps the first request local and binds a separate explicit approval to the preview',async()=>{
  const send=vi.fn().mockResolvedValueOnce(Response.json(local))
    .mockResolvedValueOnce(Response.json({...local,notice:'核验完成',remote_preview:null}))
  vi.stubGlobal('fetch',send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()}/>)
  fireEvent.click(screen.getByText('解释'))
  fireEvent.change(screen.getByLabelText('问题'),{target:{value:'解释栈的顺序'}})
  fireEvent.click(screen.getByRole('button',{name:'本地查证'}))
  expect(await screen.findByText('只发这一段')).toBeDefined()
  expect(send).toHaveBeenCalledTimes(1)
  expect(JSON.parse(send.mock.calls[0][1].body).allow_remote).toBe(false)
  fireEvent.click(screen.getByRole('button',{name:'同意本次在线讲解'}))
  await waitFor(()=>expect(screen.getByText('核验完成')).toBeDefined())
  const request=send.mock.calls[1][1]
  expect(request.headers.get('Idempotency-Key')).toBe('one')
  expect(JSON.parse(request.body)).toEqual({question:'解释栈的顺序',revision:3,intent:'explain',
    allow_remote:true,consent_token:'preview'})
})

it('dismisses the authorization without sending data',async()=>{
  const send=vi.fn().mockResolvedValueOnce(Response.json(local))
  vi.stubGlobal('fetch',send)
  render(<Ask path="/courses/c" revision={3} view={vi.fn()} close={vi.fn()}/>)
  fireEvent.click(screen.getByText('对比'))
  fireEvent.change(screen.getByLabelText('问题'),{target:{value:'栈与队列'}})
  fireEvent.click(screen.getByText('本地查证'))
  fireEvent.click(await screen.findByText('仅用本地结果'))
  expect(screen.queryByText('只发这一段')).toBeNull()
  expect(send).toHaveBeenCalledTimes(1)
})
