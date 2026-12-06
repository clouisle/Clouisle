export interface MermaidTitleInfo {
  title: string | null
  type: string | null
}

const TYPE_ALIASES: Record<string, string> = {
  graph: 'flowchart',
  sequencediagram: 'sequence',
  classdiagram: 'class',
  statediagram: 'state',
  statediagramv2: 'state',
  erdiagram: 'er',
  gantt: 'gantt',
  pie: 'pie',
  journey: 'journey',
  mindmap: 'mindmap',
  timeline: 'timeline',
  gitgraph: 'gitgraph',
  quadrantchart: 'quadrant',
  requirementdiagram: 'requirement',
  sankeybeta: 'sankey',
  xychartbeta: 'xychart',
  blockbeta: 'block',
  packetbeta: 'packet',
  architecturebeta: 'architecture',
  kanban: 'kanban',
  treemapbeta: 'treemap',
  radar: 'radar',
}

/** Diagram keys that have a localized label in `chat.message.mermaidDiagramTypes`. */
export const MERMAID_DIAGRAM_TYPES: Record<string, true> = {
  flowchart: true,
  sequence: true,
  class: true,
  state: true,
  er: true,
  gantt: true,
  pie: true,
  journey: true,
  mindmap: true,
  timeline: true,
  gitgraph: true,
  quadrant: true,
  requirement: true,
  sankey: true,
  xychart: true,
  block: true,
  packet: true,
  architecture: true,
  kanban: true,
  treemap: true,
  radar: true,
  c4: true,
}

/** Normalize a Mermaid diagram keyword into a stable label key. */
export function normalizeMermaidType(type: string | null): string | null {
  if (!type) return null
  const normalized = type.toLowerCase().replace(/[-_\s]/g, '')
  if (TYPE_ALIASES[normalized]) return TYPE_ALIASES[normalized]
  if (normalized.startsWith('c4')) return 'c4'
  return normalized
}

/**
 * Read an explicit title from Mermaid source, then the diagram type.
 *
 * Supports YAML frontmatter, `accTitle`, `%% title:` comments and the
 * `title` keyword used by gantt/pie diagrams. Returns the raw first keyword
 * as the type so callers can localize known diagram kinds and fall back to it.
 */
export function parseMermaidTitle(code: string): MermaidTitleInfo {
  const lines = code.replace(/\r\n?/g, '\n').split('\n')
  let title: string | null = null
  let type: string | null = null
  let inFrontmatter = false

  for (const raw of lines) {
    const line = raw.trim()
    if (!line) continue

    if (line === '---') {
      inFrontmatter = !inFrontmatter
      continue
    }

    if (inFrontmatter) {
      const frontmatterTitle = /^title\s*:\s*(.+)$/i.exec(line)
      if (frontmatterTitle && !title) {
        title = frontmatterTitle[1].trim().replace(/^["']|["']$/g, '')
      }
      continue
    }

    if (!type && !line.startsWith('%%')) {
      type = line.split(/[\s{[]/)[0] ?? null
    }

    const accessibilityTitle = /^accTitle\s*:\s*(.+)$/i.exec(line)
    if (accessibilityTitle && !title) {
      title = accessibilityTitle[1].trim()
    }

    const commentTitle = /^%%\s*title\s*:\s*(.+)$/i.exec(line)
    if (commentTitle && !title) {
      title = commentTitle[1].trim()
    }

    const keywordTitle = /^title\s+(.+)$/i.exec(line)
    if (keywordTitle && !title) {
      title = keywordTitle[1].trim()
    }

    const pieTitle = /^pie\s+title\s+(.+)$/i.exec(line)
    if (pieTitle && !title) {
      title = pieTitle[1].trim()
    }
  }

  return { title, type }
}
