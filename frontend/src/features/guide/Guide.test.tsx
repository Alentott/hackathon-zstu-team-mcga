// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen} from '@testing-library/react'
import {afterEach,expect,it,vi} from 'vitest'
import Guide from './Guide'

afterEach(cleanup)
it('opens the quick start, filters by error and returns to the full guide',()=>{
  HTMLDialogElement.prototype.close=function(){this.open=false}
  const close=vi.fn()
  const {container}=render(<Guide close={close}/>)
  expect(container.querySelectorAll('details')).toHaveLength(9)
  expect(container.querySelectorAll('details[open]')).toHaveLength(1)
  const input=screen.getByLabelText('搜索使用指南')
  fireEvent.change(input,{target:{value:'TRUNCATED'}})
  expect(container.querySelectorAll('details[open]')).toHaveLength(1)
  expect(screen.getByText(/一次只问一个问题/)).toBeTruthy()
  fireEvent.change(input,{target:{value:'zzzzz'}})
  expect(screen.getByRole('status').textContent).toContain('没有匹配')
  fireEvent.click(screen.getByText('清空搜索'))
  expect(container.querySelectorAll('details')).toHaveLength(9)
  fireEvent.click(screen.getByText('知道了'))
  expect(close).toHaveBeenCalledOnce()
})
