// Local synthetic course only. The server is isolated by serve.py and lives until stdin closes.
import { execFileSync, spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const root = fileURLToPath(new URL('../../',import.meta.url))
const browser = process.env.GSTACK_BROWSE || join(homedir(),'.claude/skills/gstack/browse/dist/browse')
const python = join(root,'backend/.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python')
for(const dependency of [browser,python,join(root,'frontend/dist/index.html')]) {
  if(!existsSync(dependency)) throw new Error(`E2E not run: missing ${dependency}`)
}
const server = spawn(python,['-u',join(root,'tests/e2e/serve.py')],{
  cwd:join(root,'backend'),stdio:['pipe','pipe','inherit'],env:{...process.env,PYTHONPATH:join(root,'backend')}
})
function browse(...args) {
  return execFileSync(browser,args,{cwd:root,encoding:'utf8',timeout:40000}).trim()
}
const click = selector=>browse('click',selector)
const wait = selector=>browse('wait',selector)
const check = condition=>assert.match(browse('js',`Boolean(${condition})`),/\btrue\b/,condition)
const main = '.practice .btn.primary'
try {
  const lines = createInterface({input:server.stdout})
  const {value:url} = await lines[Symbol.asyncIterator]().next()
  assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/)
  browse('goto',url)
  wait('.connected')
  for (const width of [1440,1024,390]) {
    browse('viewport',`${width}x844`)
    check('document.documentElement.scrollWidth <= window.innerWidth')
  }
  click('.hero-actions .primary')
  wait('.durations')
  click('.plan .primary')
  wait('.choices')
  check(`!document.querySelector('.practice').innerText.includes('正确答案')`)
  click('.choices button:first-child')
  click('.confidence button:first-child')
  click(main)
  wait('.challenge')
  check(`document.querySelector('.edge.broken')`)
  click('.practice > h3 + .quote-card button')
  wait('.ev-drawer canvas')
  check(`document.querySelector('.ev-quote').innerText.includes('PDF 3 / 印刷 1')`)
  browse('press','Escape')
  browse('reload')
  wait('.challenge')
  click('.challenge summary')
  click('.challenge .choice:nth-of-type(2)')
  click('.challenge .quote-card:first-of-type .btn')
  click('.challenge .stack > .btn')
  wait('.practice > p.note')
  check(`document.querySelector('.practice > p.note').textContent.includes('判断正确')`)
  click(main)
  wait('.choices')
  click('.choices button:last-child')
  click('.confidence button:first-child')
  click(main)
  wait('.practice > h3 + .quote-card')
  check(`document.querySelector('.edge.repaired')`)
  click(main)
  wait('.report-totals')
  check(`Array.from(document.querySelectorAll('.report-totals b'),e=>e.textContent).join(',')==='2,0,1'`)
  check('document.documentElement.scrollWidth <= window.innerWidth')
  console.log('E2E passed: responsive home, demo, evidence, refresh, challenge, retest and report.')
} finally {
  server.stdin.end()
}
