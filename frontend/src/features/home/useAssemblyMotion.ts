import {useLayoutEffect, type RefObject} from 'react'

let played = false
const hold = 140, premiere = 880, dwell = 180, close = 520, reopen = 640

export function useAssemblyMotion(ref: RefObject<SVGSVGElement | null>) {
  useLayoutEffect(() => {
    const svg = ref.current
    if (!svg || !window.matchMedia || !window.requestAnimationFrame) return
    const hit = svg.querySelector<SVGRectElement>('[data-hit-area]')!
    const book = svg.querySelector('[data-layer="textbook-wrapper"]')!
    const slides = svg.querySelector('[data-layer="slides-wrapper"]')!
    const guides = svg.querySelectorAll('[data-layer="annotations"],[data-layer="gap-lines"],[data-layer="lower-gap"]')
    const reduce = matchMedia('(prefers-reduced-motion: reduce)')
    const mouse = matchMedia('(any-hover: hover) and (any-pointer: fine)')
    let opening = !played && !reduce.matches && !document.hidden
    let u = opening ? 0 : 1
    let frame = 0, introTimer = 0, hoverTimer = 0
    let hovering = false

    function draw() {
      const offset = 1 - u*u*(3 - 2*u)
      book.setAttribute('transform', 'translate(0 ' + 166*offset + ')')
      slides.setAttribute('transform', 'translate(0 ' + 88*offset + ')')
      const opacity = String(Math.max(0, 1 - offset / 0.22))
      guides.forEach(el => el.setAttribute('opacity', opacity))
    }
    function move(target: 0|1, duration: number) {
      cancelAnimationFrame(frame)
      const from = u, start = performance.now()
      if (target === from) return
      function tick(now: number) {
        const delta = Math.max(0,now-start)/duration
        u = target ? Math.min(1,from+delta) : Math.max(0,from-delta)
        draw()
        if (u !== target) frame = requestAnimationFrame(tick)
        else if (opening) { opening = false; played = true }
      }
      frame = requestAnimationFrame(tick)
    }
    function enter(e: PointerEvent) {
      if (opening || hovering || e.pointerType !== 'mouse' || reduce.matches || !mouse.matches || document.hidden) return
      hovering = true
      hoverTimer = window.setTimeout(()=>move(0, close), dwell)
    }
    function leave() {
      if (!hovering) return
      hovering = false
      clearTimeout(hoverTimer)
      move(1, reopen)
    }
    function stop() {
      cancelAnimationFrame(frame)
      clearTimeout(introTimer)
      clearTimeout(hoverTimer)
    }
    function restore() {
      stop()
      hovering = opening = false
      played = true
      u = 1
      draw()
    }
    draw()
    if (opening) introTimer = window.setTimeout(()=>move(1,premiere), hold)
    else played = true
    hit.addEventListener('pointerenter',enter)
    hit.addEventListener('pointermove',enter)
    hit.addEventListener('pointerleave',leave)
    hit.addEventListener('pointercancel',leave)
    window.addEventListener('blur',restore)
    document.addEventListener('visibilitychange',restore)
    reduce.addEventListener('change',restore)
    mouse.addEventListener('change',restore)
    return ()=>{
      stop()
      hit.removeEventListener('pointerenter',enter)
      hit.removeEventListener('pointermove',enter)
      hit.removeEventListener('pointerleave',leave)
      hit.removeEventListener('pointercancel',leave)
      window.removeEventListener('blur',restore)
      document.removeEventListener('visibilitychange',restore)
      reduce.removeEventListener('change',restore)
      mouse.removeEventListener('change',restore)
    }
  },[ref])
}
