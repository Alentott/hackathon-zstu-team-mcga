// Run before Vite dev/build. Vite copies these same-origin assets into dist.
import { cpSync, existsSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const root = dirname(createRequire(import.meta.url).resolve('pdfjs-dist/package.json'))
for (const name of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
  const source = join(root, name)
  if (existsSync(source)) cpSync(source, new URL(`../../../public/pdfjs/${name}`, import.meta.url), { recursive: true })
}
