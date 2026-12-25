import MarkdownIt from 'markdown-it'

const md = new MarkdownIt({ html: false, linkify: true, breaks: true })

// 所有外部链接默认在新标签页打开，避免在 SPA 内误点跳离当前页面
const defaultLinkOpen =
  md.renderer.rules.link_open ||
  ((tokens, idx, options, _env, self) => self.renderToken(tokens, idx, options))

md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  tokens[idx].attrSet('target', '_blank')
  tokens[idx].attrSet('rel', 'noopener noreferrer')
  return defaultLinkOpen(tokens, idx, options, env, self)
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const SYMBOL_MAP: [RegExp, string][] = [
  [/\\times\b/g, '×'],
  [/\\cdot\b/g, '·'],
  [/\\div\b/g, '÷'],
  [/\\pm\b/g, '±'],
  [/\\le\b|\\leq\b/g, '≤'],
  [/\\ge\b|\\geq\b/g, '≥'],
  [/\\ne\b|\\neq\b/g, '≠'],
  [/\\approx\b/g, '≈'],
  [/\\rightarrow\b|\\to\b/g, '→'],
  [/\\leftarrow\b/g, '←'],
  [/\\leftrightarrow\b/g, '↔'],
  [/\\Rightarrow\b/g, '⇒'],
  [/\\infty\b/g, '∞'],
  [/\\sum\b/g, '∑'],
  [/\\alpha\b/g, 'α'],
  [/\\beta\b/g, 'β'],
  [/\\gamma\b/g, 'γ'],
  [/\\lambda\b/g, 'λ'],
  [/\\mu\b/g, 'μ'],
  [/\\pi\b/g, 'π'],
  [/\\Delta\b/g, 'Δ'],
  [/\\log_2\b/g, 'log₂'],
  [/\\log\b/g, 'log'],
  [/\\left\s*/g, ''],
  [/\\right\s*/g, ''],
  [/\\,/g, ' '],
  [/\\;/g, ' '],
]

function formatTex(tex: string): string {
  let out = escapeHtml(tex.trim())
  // \text{...} / \mathrm{...} / \mathbf{...}
  out = out.replace(/\\(?:text|mathrm)\{([^{}]+)\}/g, '<span class="math-text">$1</span>')
  out = out.replace(/\\mathbf\{([^{}]+)\}/g, '<strong>$1</strong>')
  // \frac{a}{b}（最多两层嵌套）
  for (let i = 0; i < 2; i++) {
    out = out.replace(
      /\\frac\{([^{}]+)\}\{([^{}]+)\}/g,
      '<span class="math-frac"><span class="math-num">$1</span><span class="math-den">$2</span></span>',
    )
  }
  for (const [pattern, replacement] of SYMBOL_MAP) {
    out = out.replace(pattern, replacement)
  }
  // 上下标：^{...} / ^x 与 _{...} / _x
  out = out.replace(/\^\{([^{}]+)\}/g, '<sup>$1</sup>')
  out = out.replace(/_\{([^{}]+)\}/g, '<sub>$1</sub>')
  out = out.replace(/\^([A-Za-z0-9+\-]+)/g, '<sup>$1</sup>')
  out = out.replace(/_([A-Za-z0-9]+)/g, '<sub>$1</sub>')
  return out
}

/** 渲染 Markdown：支持围栏代码块、响应式表格、外链新标签页及常用计网 LaTeX 公式。 */
export function renderMarkdown(raw: string): string {
  if (!raw) return ''
  const mathTokens: string[] = []
  const stash = (html: string) => {
    const id = mathTokens.length
    mathTokens.push(html)
    return `@@CNRAGMATH${id}@@`
  }

  // 保护围栏代码块和行内代码，不对代码中的 $ 做公式替换
  const codeSegments: string[] = []
  let safe = raw.replace(/(```[\s\S]*?```|`[^`\n]+`)/g, (m) => {
    const id = codeSegments.length
    codeSegments.push(m)
    return `@@CNRAGCODE${id}@@`
  })

  // 块级公式 $$...$$ 与 \[...\]
  safe = safe.replace(/\$\$([\s\S]+?)\$\$/g, (_, body: string) =>
    stash(`<div class="math-block">${formatTex(body)}</div>`),
  )
  safe = safe.replace(/\\\[([\s\S]+?)\\\]/g, (_, body: string) =>
    stash(`<div class="math-block">${formatTex(body)}</div>`),
  )
  // 行内公式 $...$（避免匹配纯价格如 $100）与 \(...\)
  safe = safe.replace(/\$([^\n$]+?)\$/g, (full, body: string) => {
    if (/^\d+(?:\.\d+)?$/.test(body.trim())) return full
    return stash(`<span class="math-inline">${formatTex(body)}</span>`)
  })
  safe = safe.replace(/\\\(([^\n]+?)\\\)/g, (_, body: string) =>
    stash(`<span class="math-inline">${formatTex(body)}</span>`),
  )

  // 还原代码片段后交给 markdown-it 渲染
  safe = safe.replace(/@@CNRAGCODE(\d+)@@/g, (_, idx: string) => codeSegments[Number(idx)] ?? '')
  let html = md.render(safe)
  // 还原数学公式占位符
  html = html.replace(/@@CNRAGMATH(\d+)@@/g, (_, idx: string) => mathTokens[Number(idx)] ?? '')
  // 表格加横向滚动包裹层，避免窄屏撑爆宽度
  html = html.replace(/<table>/g, '<div class="answer-table-wrap"><table>').replace(/<\/table>/g, '</table></div>')
  return html
}
