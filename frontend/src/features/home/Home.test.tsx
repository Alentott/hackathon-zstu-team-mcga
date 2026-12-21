import {cleanup, fireEvent, render, screen} from '@testing-library/react'
import {afterEach, expect, it, vi, beforeAll, afterAll} from 'vitest'
import Home from './Home'

// Mock matchMedia for Assembly component
const originalMatchMedia = window.matchMedia
beforeAll(() => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
})

afterAll(() => {
  window.matchMedia = originalMatchMedia
})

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

it('keeps the drawing decorative and separates course navigation from deletion',()=>{
  const open=vi.fn(), remove=vi.fn()
  const custom={id:'7',title:'机械制图',mode:'custom' as const,revision:2}
  const demo={...custom,id:'8',title:'数据结构',mode:'demo' as const}
  render(<Home courses={[custom,demo]} ready open={open} remove={remove}/>)
  fireEvent.click(screen.getByRole('button',{name:'删除机械制图'}))
  expect(remove).toHaveBeenCalledWith(custom)
  expect(open).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText(custom.title))
  expect(open).toHaveBeenCalledWith(custom,'sources')
  fireEvent.click(screen.getByText(demo.title))
  expect(open).toHaveBeenCalledWith(demo,'study')
})
