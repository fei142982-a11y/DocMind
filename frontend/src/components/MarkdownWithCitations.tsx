import React, { useState } from 'react'
import { Check, Copy } from 'lucide-react'
import type { RetrievedChunk } from '../types'

interface Props {
  content: string
  citations: RetrievedChunk[]
  activeCitationIndex: number | null
  onSelectCitation: (chunk: RetrievedChunk) => void
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false)
  const handleCopy = () => {
    navigator.clipboard?.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="my-2.5 overflow-hidden rounded-lg border border-slate-200 bg-slate-900 text-slate-100">
      <div className="flex items-center justify-between border-b border-slate-800 bg-slate-950/60 px-3 py-1.5 text-[11px] text-slate-400">
        <span className="font-mono uppercase tracking-wider">{lang || 'code'}</span>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-slate-300 transition hover:bg-slate-800 hover:text-white"
        >
          {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
          {copied ? '已复制' : '复制'}
        </button>
      </div>
      <pre className="overflow-x-auto p-3 text-xs leading-relaxed">
        <code>{code}</code>
      </pre>
    </div>
  )
}

export const MarkdownWithCitations: React.FC<Props> = ({
  content,
  citations,
  activeCitationIndex,
  onSelectCitation,
}) => {
  const citationMap = new Map<number, RetrievedChunk>()
  citations.forEach((c) => citationMap.set(c.citation_index, c))

  const renderInline = (text: string, keyPrefix: string): React.ReactNode[] => {
    // Tokenize inline code, bold, and [n] citations
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[\d+\])/g
    const nodes: React.ReactNode[] = []
    let lastIdx = 0
    let match: RegExpExecArray | null

    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > lastIdx) {
        nodes.push(text.slice(lastIdx, match.index))
      }
      const token = match[0]
      const k = `${keyPrefix}-${match.index}`

      if (token.startsWith('`') && token.endsWith('`')) {
        nodes.push(
          <code
            key={k}
            className="mx-0.5 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[12px] text-indigo-700 border border-slate-200/80"
          >
            {token.slice(1, -1)}
          </code>,
        )
      } else if (token.startsWith('**') && token.endsWith('**')) {
        nodes.push(
          <strong key={k} className="font-semibold text-slate-900">
            {renderInline(token.slice(2, -2), `${k}-b`)}
          </strong>,
        )
      } else if (/^\[\d+\]$/.test(token)) {
        const num = Number(token.slice(1, -1))
        const chunk = citationMap.get(num)
        if (chunk) {
          const isActive = activeCitationIndex === num
          nodes.push(
            <button
              key={k}
              type="button"
              onClick={() => onSelectCitation(chunk)}
              title={`点击定位原文：《${chunk.document_title}》${chunk.section_path ? ` · ${chunk.section_path}` : ''}`}
              className={`mx-0.5 inline-flex -translate-y-0.5 cursor-pointer items-center justify-center rounded-full px-1.5 py-0 text-[11px] font-semibold leading-5 transition ${
                isActive
                  ? 'bg-indigo-600 text-white shadow-sm ring-2 ring-indigo-300'
                  : 'bg-indigo-50 text-indigo-700 hover:bg-indigo-600 hover:text-white border border-indigo-200'
              }`}
            >
              {num}
            </button>,
          )
        } else {
          nodes.push(
            <span key={k} className="text-xs text-slate-400">
              {token}
            </span>,
          )
        }
      }
      lastIdx = match.index + token.length
    }

    if (lastIdx < text.length) {
      nodes.push(text.slice(lastIdx))
    }
    return nodes
  }

  // Split fenced code blocks first so we never parse inside code
  const segments = content.split(/(```[\s\S]*?```)/g)
  const elements: React.ReactNode[] = []

  segments.forEach((seg, segIdx) => {
    if (!seg) return
    if (seg.startsWith('```') && seg.endsWith('```')) {
      const inner = seg.slice(3, -3)
      const firstNl = inner.indexOf('\n')
      const lang = firstNl >= 0 ? inner.slice(0, firstNl).trim() : ''
      const code = firstNl >= 0 ? inner.slice(firstNl + 1).replace(/\n$/, '') : inner
      elements.push(<CodeBlock key={`code-${segIdx}`} lang={lang} code={code} />)
      return
    }

    const lines = seg.split('\n')
    let i = 0
    while (i < lines.length) {
      const line = lines[i]
      const trimmed = line.trim()

      if (!trimmed) {
        i++
        continue
      }

      // Headings
      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/)
      if (hMatch) {
        const level = hMatch[1].length
        const cls =
          level <= 2
            ? 'mt-3 mb-1.5 text-[15px] font-semibold text-slate-900'
            : 'mt-2.5 mb-1 text-sm font-semibold text-slate-800'
        elements.push(
          <div key={`h-${segIdx}-${i}`} className={cls}>
            {renderInline(hMatch[2], `h-${segIdx}-${i}`)}
          </div>,
        )
        i++
        continue
      }

      // Markdown table
      if (
        trimmed.includes('|') &&
        i + 1 < lines.length &&
        /^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$/.test(lines[i + 1].trim())
      ) {
        const parseRow = (r: string) =>
          r
            .trim()
            .replace(/^\|/, '')
            .replace(/\|$/, '')
            .split('|')
            .map((c) => c.trim())
        const headers = parseRow(trimmed)
        const rows: string[][] = []
        let j = i + 2
        while (j < lines.length && lines[j].trim().includes('|')) {
          rows.push(parseRow(lines[j]))
          j++
        }
        elements.push(
          <div key={`tbl-${segIdx}-${i}`} className="my-2.5 overflow-x-auto rounded-lg border border-slate-200">
            <table className="min-w-full border-collapse text-xs">
              <thead className="bg-slate-50 text-slate-700">
                <tr>
                  {headers.map((h, hi) => (
                    <th key={hi} className="border-b border-slate-200 px-3 py-2 text-left font-semibold">
                      {renderInline(h, `th-${segIdx}-${i}-${hi}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {rows.map((r, ri) => (
                  <tr key={ri} className="hover:bg-slate-50/70">
                    {r.map((cell, ci) => (
                      <td key={ci} className="px-3 py-2 text-slate-700">
                        {renderInline(cell, `td-${segIdx}-${i}-${ri}-${ci}`)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>,
        )
        i = j
        continue
      }

      // Unordered list
      if (/^[-*•]\s+/.test(trimmed)) {
        const items: string[] = []
        let j = i
        while (j < lines.length && /^[-*•]\s+/.test(lines[j].trim())) {
          items.push(lines[j].trim().replace(/^[-*•]\s+/, ''))
          j++
        }
        elements.push(
          <ul key={`ul-${segIdx}-${i}`} className="my-1.5 list-disc space-y-1 pl-5 text-[14px] leading-relaxed text-slate-700">
            {items.map((item, idx) => (
              <li key={idx}>{renderInline(item, `uli-${segIdx}-${i}-${idx}`)}</li>
            ))}
          </ul>,
        )
        i = j
        continue
      }

      // Ordered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items: string[] = []
        let j = i
        while (j < lines.length && /^\d+\.\s+/.test(lines[j].trim())) {
          items.push(lines[j].trim().replace(/^\d+\.\s+/, ''))
          j++
        }
        elements.push(
          <ol key={`ol-${segIdx}-${i}`} className="my-1.5 list-decimal space-y-1 pl-5 text-[14px] leading-relaxed text-slate-700">
            {items.map((item, idx) => (
              <li key={idx}>{renderInline(item, `oli-${segIdx}-${i}-${idx}`)}</li>
            ))}
          </ol>,
        )
        i = j
        continue
      }

      // Normal paragraph
      elements.push(
        <p key={`p-${segIdx}-${i}`} className="my-1.5 text-[14px] leading-relaxed text-slate-800 whitespace-pre-wrap">
          {renderInline(line, `p-${segIdx}-${i}`)}
        </p>,
      )
      i++
    }
  })

  return <div className="space-y-0.5">{elements}</div>
}
