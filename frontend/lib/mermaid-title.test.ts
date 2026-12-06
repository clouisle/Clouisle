import { describe, expect, test } from 'bun:test'
import { normalizeMermaidType, parseMermaidTitle } from './mermaid-title'

describe('parseMermaidTitle', () => {
  test('reads YAML frontmatter titles and the diagram type', () => {
    expect(
      parseMermaidTitle('---\ntitle: Billing flow\n---\nflowchart TD\n  A-->B')
    ).toEqual({ title: 'Billing flow', type: 'flowchart' })
  })

  test('reads accessibility titles and title comments', () => {
    expect(
      parseMermaidTitle('sequenceDiagram\naccTitle: Checkout\nA->>B: hi')
    ).toEqual({ title: 'Checkout', type: 'sequenceDiagram' })
    expect(
      parseMermaidTitle('%% title: Signup\nstateDiagram-v2\n  [*] --> Active')
    ).toEqual({ title: 'Signup', type: 'stateDiagram-v2' })
  })

  test('reads keyword titles used by gantt and pie diagrams', () => {
    expect(parseMermaidTitle('gantt\n  title Release plan\n  dateFormat YYYY-MM-DD')).toEqual({
      title: 'Release plan',
      type: 'gantt',
    })
    expect(parseMermaidTitle('pie title Pets\n  "Dogs": 3')).toEqual({
      title: 'Pets',
      type: 'pie',
    })
  })

  test('returns an empty title when the source has none', () => {
    expect(parseMermaidTitle('graph TD\n  A-->B')).toEqual({
      title: null,
      type: 'graph',
    })
  })
})

describe('normalizeMermaidType', () => {
  test('maps aliases and beta/version suffixes', () => {
    expect(normalizeMermaidType('graph')).toBe('flowchart')
    expect(normalizeMermaidType('sequenceDiagram')).toBe('sequence')
    expect(normalizeMermaidType('stateDiagram-v2')).toBe('state')
    expect(normalizeMermaidType('xychart-beta')).toBe('xychart')
    expect(normalizeMermaidType('C4Context')).toBe('c4')
  })

  test('keeps unknown types as lowercase tokens and null', () => {
    expect(normalizeMermaidType('customDiagram')).toBe('customdiagram')
    expect(normalizeMermaidType(null)).toBeNull()
  })
})
