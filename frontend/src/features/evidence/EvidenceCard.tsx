import { ArrowUpRight, FileText } from 'lucide-react'
import type { Evidence } from '../../api/client'
import { citation } from './QuotePanel'

// Evidence cards for the ask drawer. Rules baked in here:
// - Numbers follow the server array order; no subject names are invented when
//   the API does not label which fragment belongs to which compared term.
// - printed_label / pdf_page are hidden when absent — never guessed.
// - Adjacent fragments from the same source, version and ordinal render as one visual
//   reading group, but every fragment keeps its own id, number and quote.
//   Grouped fragments are NOT concatenated into a new "original" quote.

interface Group { key: string; items: Array<{ evidence: Evidence; number: number }> }

export function evidenceGroups(evidence: readonly Evidence[]): Group[] {
  const groups: Group[] = []
  evidence.forEach((item, index) => {
    const last = groups[groups.length - 1]
    const previous = last?.items[0].evidence
    const entry = { evidence: item, number: index + 1 }
    if (previous && previous.source_id === item.source_id &&
        previous.version === item.version && previous.ordinal === item.ordinal) {
      last.items.push(entry)
    } else {
      groups.push({ key: item.id, items: [entry] })
    }
  })
  return groups
}

export function EvidenceCard({ evidence, number, view }: {
  evidence: Evidence
  number: number
  view: (id: string) => void
}) {
  const hasPage = evidence.pdf_page != null
  return <article className="ev-card" data-evidence={evidence.id}>
    <header className="row spread">
      <button className="ev-card-open" onClick={() => view(evidence.id)}>
        <span className="ev-num">{number}</span>
        <span>{citation(evidence)}</span>
        <ArrowUpRight size={15} aria-hidden />
      </button>
      <span className="tag">{evidence.role === 'textbook' ? '教材' : evidence.role === 'slides' ? '课件' : '作业'}</span>
    </header>
    <p className="ev-meta">{evidence.name} · 版本 v{evidence.version}
      {!hasPage && ' · 无 PDF 页'}</p>
    <blockquote className="ev-text">{evidence.quote}</blockquote>
    <footer className="row">
      <button className="btn small" onClick={() => view(evidence.id)} disabled={!hasPage}
        title={hasPage ? undefined : '这段资料没有 PDF 原页'}>
        <FileText size={15} aria-hidden />{hasPage ? `查看原页 PDF ${evidence.pdf_page}` : '仅文本片段'}
      </button>
    </footer>
  </article>
}

export function AnswerEvidence({ evidence, view }: { evidence: readonly Evidence[]; view: (id: string) => void }) {
  if (!evidence.length) return <p className="muted" role="status">这次查证没有得到可展示的教材原文。</p>
  const groups = evidenceGroups(evidence)
  return <div className="stack ev-cards">
    {groups.map(group => group.items.length > 1
      ? <div className="ev-group" key={group.key}>
          <p className="eyebrow">同页引用 · 每段均为独立原文</p>
          {group.items.map(({ evidence: item, number }) =>
            <EvidenceCard key={item.id} evidence={item} number={number} view={view} />)}
        </div>
      : group.items.map(({ evidence: item, number }) =>
          <EvidenceCard key={item.id} evidence={item} number={number} view={view} />))}
  </div>
}
