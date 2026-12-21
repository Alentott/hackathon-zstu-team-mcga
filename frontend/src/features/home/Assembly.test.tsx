import { describe, it, expect, vi, beforeAll, afterAll } from 'vitest'
import { render } from '@testing-library/react'
import Assembly from './Assembly'

// Mock matchMedia for all tests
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

describe('Assembly Component', () => {
  it('renders SVG with correct viewBox and aria-label', () => {
    const { container } = render(<Assembly />)
    const svg = container.querySelector('svg')
    expect(svg).toBeTruthy()
    expect(svg?.getAttribute('viewBox')).toBe('0 0 640 510')
    expect(svg?.getAttribute('aria-label')).toBe('教材、课件和习题分层装配示意图')
  })

  it('has hit area for hover detection', () => {
    const { container } = render(<Assembly />)
    const hitArea = container.querySelector('[data-hit-area="true"]')
    expect(hitArea).toBeTruthy()
    expect(hitArea?.getAttribute('x')).toBe('65')
    expect(hitArea?.getAttribute('y')).toBe('20')
    expect(hitArea?.getAttribute('width')).toBe('455')
    expect(hitArea?.getAttribute('height')).toBe('458')
  })

  it('has textbook wrapper layer', () => {
    const { container } = render(<Assembly />)
    const bookWrapper = container.querySelector('[data-layer="textbook-wrapper"]')
    expect(bookWrapper).toBeTruthy()
  })

  it('has slides wrapper layer', () => {
    const { container } = render(<Assembly />)
    const slidesWrapper = container.querySelector('[data-layer="slides-wrapper"]')
    expect(slidesWrapper).toBeTruthy()
  })

  it('has annotations layer', () => {
    const { container } = render(<Assembly />)
    const annotations = container.querySelector('[data-layer="annotations"]')
    expect(annotations).toBeTruthy()
  })

  it('has exercises layer at fixed position', () => {
    const { container } = render(<Assembly />)
    const exercisesLayer = container.querySelector('[data-layer="exercises"]')
    expect(exercisesLayer).toBeTruthy()
    expect(exercisesLayer?.getAttribute('transform')).toBe('translate(0 215)')
  })

  it('shows all three annotation labels', () => {
    const { container } = render(<Assembly />)
    const texts = container.querySelectorAll('text')
    const labelTexts = Array.from(texts).filter(t =>
      t.textContent === '教材' || t.textContent === '课件' || t.textContent === '习题'
    )
    expect(labelTexts.length).toBe(3)
  })

  it('has correct annotation numbers', () => {
    const { container } = render(<Assembly />)
    const numbers = container.querySelectorAll('text')
    const numberTexts = Array.from(numbers).filter(t =>
      t.textContent === '01' || t.textContent === '02' || t.textContent === '03'
    )
    expect(numberTexts.length).toBe(3)
  })

  it('preserves pencil element', () => {
    const { container } = render(<Assembly />)
    const pencilGroup = container.querySelector('g[transform*="translate(39 386)"]')
    expect(pencilGroup).toBeTruthy()
  })

  it('preserves all original SVG structure', () => {
    const { container } = render(<Assembly />)

    // Check that SVG has proper structure
    const svg = container.querySelector('svg')
    expect(svg).toBeTruthy()

    // Check for defs section
    const defs = svg?.querySelector('defs')
    expect(defs).toBeTruthy()

    // Check viewBox is preserved
    expect(svg?.getAttribute('viewBox')).toBe('0 0 640 510')
  })

  it('maintains yellow and black color scheme', () => {
    const { container } = render(<Assembly />)

    // Check that yellow is used (#ffcf00)
    const elementsWithYellow = container.querySelectorAll('[fill="#ffcf00"]')
    expect(elementsWithYellow.length).toBeGreaterThan(0)

    // Check that ink color is used (#19232e)
    const elementsWithInk = container.querySelectorAll('[fill="#19232e"]')
    expect(elementsWithInk.length).toBeGreaterThan(0)
  })

  it('has gap lines between layers', () => {
    const { container } = render(<Assembly />)
    const gapLines = container.querySelector('[data-layer="gap-lines"]')
    expect(gapLines).toBeTruthy()
  })

  it('initial transform values are set (collapsed state)', () => {
    const { container } = render(<Assembly />)

    // On first render, should start in collapsed state
    const bookWrapper = container.querySelector('[data-layer="textbook-wrapper"]')
    const slidesWrapper = container.querySelector('[data-layer="slides-wrapper"]')

    // Initial collapsed positions
    expect(bookWrapper?.getAttribute('transform')).toMatch(/translate\(0 \d+\)/)
    expect(slidesWrapper?.getAttribute('transform')).toMatch(/translate\(0 \d+\)/)
  })
})
