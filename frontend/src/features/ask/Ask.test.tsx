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
  if(status==='conflict')expect(screen.getAllByRole('button')).toHaveLength(4) // two cards: locate + open page
  if(status==='derived')expect(screen.getByText('<b>推导</b>').children).toHaveLength(0)
  if(!data.evidence.length)expect(screen.queryByRole('button')).toBeNull()
})

it('shows the diagnosis code and not a model draft', () => {
  const data: Answer = {
    status:'quoted', request_id:'r', cache:'miss', route_reason:'rejected',
    notice:'第 2 条讲解的依据未能核实，已显示教材原文。',
    usage:{calls:1,input_total:1,cached_input:0,output_total:1,usage_state:'known'},
    claims:[], evidence:[],
    diagnosis:{outcome:'rejected', reason_code:'unknown_evidence', claim_index:1,
      parser_mode:'raw', expected_count:2, actual_count:2},
  }
  render(<AnswerPanel data={data} view={vi.fn()}/>)
  expect(screen.getByText('第 2 条讲解的依据未能核实，已显示教材原文。')).toBeDefined()
  expect(screen.getByText('诊断码 unknown_evidence')).toBeDefined()
  expect(screen.queryByText(/SECRET_DRAFT/)).toBeNull()
})
