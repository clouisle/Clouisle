type MarkdownNode = {
  type?: string
  value?: unknown
  children?: MarkdownNode[]
}

function transformNode(node: MarkdownNode) {
  if (!Array.isArray(node.children)) return
  const nextChildren: MarkdownNode[] = []
  for (const child of node.children) {
    if (
      child.type === 'text' &&
      typeof child.value === 'string' &&
      child.value.includes('\n') &&
      node.type !== 'code' &&
      node.type !== 'inlineCode'
    ) {
      const lines = child.value.split('\n')
      lines.forEach((line, index) => {
        if (index > 0) nextChildren.push({ type: 'break' })
        if (line.length > 0) nextChildren.push({ ...child, value: line })
      })
      continue
    }
    transformNode(child)
    nextChildren.push(child)
  }
  node.children = nextChildren
}

/**
 * Treat single newlines inside Markdown text as hard line breaks (similar to
 * remark-breaks), while leaving code blocks and inline code untouched.
 */
export function remarkLineBreaks() {
  return (tree: unknown) => {
    if (tree && typeof tree === 'object') {
      transformNode(tree as MarkdownNode)
    }
  }
}
