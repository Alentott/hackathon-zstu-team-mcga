import type { Evidence } from '../../api/client'

export const roleNames = { textbook: '教材', slides: '课件', exercise: '作业' } as const

export function citation(evidence: Evidence) {
  const role = roleNames[evidence.role as keyof typeof roleNames]
  if (evidence.pdf_page == null) return `${role} · 文本片段 ${evidence.ordinal}`
  return `${role} · PDF ${evidence.pdf_page}${evidence.printed_label ? ` / 印刷 ${evidence.printed_label}` : ''}`
}

export default function QuotePanel({ evidence }: { evidence: Evidence }) {
  return (
    <aside className="ev-quote" aria-label="引用原文">
      <div className="eyebrow">01 / 引用原文</div>
      <h3>{citation(evidence)}</h3>
      <div className="muted">{evidence.name} · v{evidence.version}</div>
      <blockquote><mark>{evidence.quote}</mark></blockquote>
      {evidence.pdf_page == null && <p className="muted">这段作业来自粘贴的文本，没有 PDF 原页。</p>}
    </aside>
  )
}
