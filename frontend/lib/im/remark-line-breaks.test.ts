import { expect, test } from 'bun:test'

import { remarkLineBreaks } from './remark-line-breaks'

type MdNode = {
  type?: string
  value?: unknown
  children?: MdNode[]
}

test('turns single newlines inside markdown text into break nodes', () => {
  const tree: MdNode = {
    type: 'root',
    children: [
      {
        type: 'paragraph',
        children: [{ type: 'text', value: '第一行\n第二行\n第三行' }],
      },
    ],
  }

  remarkLineBreaks()(tree)

  expect(tree.children?.[0]?.children).toEqual([
    { type: 'text', value: '第一行' },
    { type: 'break' },
    { type: 'text', value: '第二行' },
    { type: 'break' },
    { type: 'text', value: '第三行' },
  ])
})

test('splits nested inline text but leaves code blocks and inline code untouched', () => {
  const inlineCode: MdNode = { type: 'inlineCode', value: 'a\nb' }
  const codeBlock: MdNode = { type: 'code', value: 'code\nblock' }
  const emphasis: MdNode = {
    type: 'emphasis',
    children: [{ type: 'text', value: 'bold\nline' }],
  }
  const tree: MdNode = {
    type: 'root',
    children: [
      {
        type: 'paragraph',
        children: [inlineCode, emphasis],
      },
      codeBlock,
    ],
  }

  remarkLineBreaks()(tree)

  expect(inlineCode).toEqual({ type: 'inlineCode', value: 'a\nb' })
  expect(codeBlock).toEqual({ type: 'code', value: 'code\nblock' })
  expect(emphasis.children).toEqual([
    { type: 'text', value: 'bold' },
    { type: 'break' },
    { type: 'text', value: 'line' },
  ])
})
