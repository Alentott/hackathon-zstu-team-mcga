import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { Current, Evidence } from '../../api/client'
import Workbench from './Workbench'

afterEach(()=>{
  cleanup()
  vi.unstubAllGlobals()
})

it('retries the failed inline quote and announces the selected mobile panel',async()=>{
  const state:Current = {
    run:{id:'r',revision:1,has_retest:false,current_question_id:'q',cursor:0,state:'active',next_action:'advance',
      steps:[{concept_id:'a',label:'概念',state:'passed',reason:'unseen'}]},
    question:null,
    last_feedback:{question_id:'q',choice_id:'one',choice_text:'甲',answer_id:'one',answer_text:'甲',
      correct:true,prompt:'题目',explanation:'解释',trace:[],challenge:null,evidence_ids:['ref']}
  }
  const evidence:Evidence = {id:'ref',source_id:'s',name:'教材',role:'textbook',version:1,ordinal:3,
    pdf_page:3,printed_label:'1',start:0,end:4,quote:'引用内容'}
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({revision:1,nodes:[],edges:[],warnings:[]}))
    .mockResolvedValueOnce(Response.json(state))
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(Response.json(evidence))
  vi.stubGlobal('fetch',fetch)
  render(<Workbench course={{id:'c',title:'测试',mode:'demo',revision:1}} rid="r" report={false}
    compact={false} go={vi.fn()} refresh={vi.fn()}/>)
  fireEvent.click(await screen.findByText('重试加载引文'))
  expect(await screen.findByText('引用内容')).toBeDefined()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(fetch.mock.calls[3][0]).toBe('/api/v1/courses/c/evidence/ref')
  const tab = screen.getByRole('button',{name:'地图'})
  fireEvent.click(tab)
  expect(tab.getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByRole('button',{name:'练习'}).getAttribute('aria-pressed')).toBe('false')
})
