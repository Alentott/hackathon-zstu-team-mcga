import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import type { Answer } from '../../api/client'
import { AnswerPanel } from './Ask'

afterEach(cleanup)
it.each([
  ['quoted','原文摘录'], ['derived','条件推导'], ['conflict','资料冲突'],
  ['insufficient','证据不足'], ['unavailable','讲解暂不可用']
] as const)('renders the %s outcome without inventing a claim', (status,title)=>{
  const data: Answer = {
    status, request_id:'r', cache:'bypass', route_reason:'local', notice:'请核对',
    usage:{calls:0,input_total:0,cached_input:0,output_total:0,usage_state:'known'},
    claims:[], evidence:[]
  }
  if (status==='quoted'||status==='derived'||status==='conflict') {
    data.evidence = [3,4].map(n=>({id:`p${n}`,source_id:'s',name:'示例',role:'slides',
      version:1,ordinal:n,pdf_page:n,printed_label:null,start:0,end:3,quote:n===3?'要考。':'不考。'}))
  }
  if(status==='derived')data.claims.push({text:'<b>推导</b>',kind:'derived',conditions:['条件一'],evidence_ids:['p3']})
  render(<AnswerPanel data={data} view={vi.fn()}/>)
  expect(screen.getByRole('heading').textContent).toEqual(title)
  if(status==='conflict')expect(screen.getAllByRole('button')).toHaveLength(2)
  if(status==='derived')expect(screen.getByText('<b>推导</b>').children).toHaveLength(0)
  if(!data.evidence.length)expect(screen.queryByRole('button')).toBeNull()
})
