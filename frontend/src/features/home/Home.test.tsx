import {cleanup, fireEvent, render, screen} from '@testing-library/react'
import {afterEach, expect, it, vi} from 'vitest'
import Home from './Home'

afterEach(cleanup)
it('requires a title before creating a custom course',()=>{
  render(<Home courses={[]} ready open={vi.fn()} remove={vi.fn()}/>)
  fireEvent.click(screen.getByText('导入我的资料'))
  expect(screen.getByLabelText('课程名称')).toBeDefined()
  expect(screen.getByText('新建并导入').closest('button')?.disabled).toBe(true)
})
it('only creates a sample on click; failures do not produce courses',async()=>{
  const open = vi.fn()
  const mock = vi.spyOn(globalThis,'fetch').mockRejectedValue(new Error())
  render(<Home courses={[]} ready open={open} remove={vi.fn()}/>)
  expect(mock).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('体验示例课程'))
  expect(await screen.findByRole('alert')).toBeDefined()
  expect(open).not.toHaveBeenCalled()
})
