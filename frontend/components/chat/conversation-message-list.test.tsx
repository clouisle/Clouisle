import { describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import type { ChatMessage, ChatPreviewPayload, FilePart } from './types'

const messageProps: Array<Record<string, unknown>> = []

mock.module('./message', () => ({
  Message: (props: {
    message: { id: string }
    afterContent?: React.ReactNode
    onOpenCodePreview?: (payload: ChatPreviewPayload) => void
  }) => {
    messageProps.push(props)
    return (
      <div data-message-id={props.message.id}>
        {props.afterContent}
      </div>
    )
  },
}))

mock.module('./artifact-file-list', () => ({
  ArtifactFileList: ({
    files,
    onOpenPreview,
  }: {
    files: FilePart[]
    onOpenPreview?: (file: FilePart) => void
  }) => (
    <div data-artifact-files={files.map((file) => file.filename).join(',')}>
      <button
        type="button"
        data-artifact-preview={files[0]?.filename}
        onClick={() => files[0] && onOpenPreview?.(files[0])}
      />
    </div>
  ),
}))

mock.module('./code-preview-canvas', () => ({
  CodePreviewCanvas: ({ preview, onClose }: { preview: ChatPreviewPayload; onClose: () => void }) => (
    <div data-preview-id={preview.id}>
      <button type="button" data-preview-close onClick={onClose}>close preview</button>
    </div>
  ),
}))

const { ConversationMessageList } = await import('./conversation-message-list')

const artifactFile: FilePart = {
  type: 'file',
  path: '/workspace/report.csv',
  filename: 'report.csv',
  url: '/api/v1/upload/files/sandbox-artifacts/2026/01/report.csv',
  mimeType: 'text/csv',
  size: 2048,
}

const messages: ChatMessage[] = [
  { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'Hello' }] },
  {
    id: 'assistant-1',
    role: 'assistant',
    parts: [
      { type: 'tool-call', toolCallId: 'call-1', toolName: 'artifact', input: {} },
      {
        type: 'tool-result',
        toolCallId: 'call-1',
        toolName: 'artifact',
        output: {
          success: true,
          artifacts: [{
            path: artifactFile.path,
            filename: artifactFile.filename,
            url: artifactFile.url,
            size: artifactFile.size,
            content_type: artifactFile.mimeType,
          }],
        },
      },
      { type: 'text', text: 'Done' },
    ],
  },
  { id: 'assistant-2', role: 'assistant', parts: [{ type: 'text', text: 'No artifacts' }] },
]

describe('ConversationMessageList', () => {
  test('renders each message read-only with the shared display flags', () => {
    messageProps.length = 0
    const html = renderToStaticMarkup(
      <ConversationMessageList
        messages={messages}
        hideToolCalls
        hideMessageActions
        hideReasoning
        hideCitations
        conversationId="conversation-1"
        showErrorDetail
        className="custom-class"
      />,
    )

    expect(html).toContain('relative flex min-h-0 flex-1 flex-col custom-class')
    expect(html).toContain('min-h-0 flex-1 overflow-y-auto')
    expect(html).toContain('data-message-id="user-1"')
    expect(html).toContain('data-message-id="assistant-1"')
    expect(html).toContain('data-message-id="assistant-2"')
    expect(html).toContain('data-artifact-files="report.csv"')
    expect(messageProps).toHaveLength(3)
    expect(messageProps[0]).toMatchObject({
      hideToolCalls: true,
      hideMessageActions: true,
      hideReasoning: true,
      hideCitations: true,
      conversationId: 'conversation-1',
      showErrorDetail: true,
    })
    expect(typeof messageProps[0].onOpenCodePreview).toBe('function')
  })

  test('hides artifact lists for user messages, artifact-less replies, and hideArtifactList', () => {
    messageProps.length = 0
    const visible = renderToStaticMarkup(<ConversationMessageList messages={messages} />)
    expect((visible.match(/data-artifact-file-list|data-artifact-files/g) ?? []).length).toBe(1)

    const hidden = renderToStaticMarkup(
      <ConversationMessageList messages={messages} hideArtifactList />,
    )
    expect(hidden).not.toContain('data-artifact-files')
  })

  test('renders an empty list without message items', () => {
    const html = renderToStaticMarkup(<ConversationMessageList messages={[]} />)

    expect(html).not.toContain('data-message-id')
  })

  test('opens and closes the shared preview canvas for code blocks and artifacts', async () => {
    messageProps.length = 0
    let renderer!: ReactTestRenderer
    await act(async () => {
      renderer = create(<ConversationMessageList messages={messages} />)
    })

    const openCodePreview = messageProps[0].onOpenCodePreview as (payload: ChatPreviewPayload) => void
    const codePreview: ChatPreviewPayload = {
      id: 'code-1',
      kind: 'html',
      language: 'html',
      code: '<h1>Preview</h1>',
    }
    await act(async () => {
      openCodePreview(codePreview)
      await new Promise((resolve) => setTimeout(resolve, 50))
    })

    expect(renderer.root.findByProps({ 'data-preview-id': 'code-1' })).toBeDefined()
    await act(() => renderer.root.findByProps({ 'data-preview-close': true }).props.onClick())
    expect(renderer.root.findAllByProps({ 'data-preview-id': 'code-1' })).toHaveLength(0)

    await act(async () => {
      renderer.root.findByProps({ 'data-artifact-preview': 'report.csv' }).props.onClick()
      await new Promise((resolve) => setTimeout(resolve, 50))
    })

    expect(
      renderer.root.findByProps({ 'data-preview-id': 'artifact:/workspace/report.csv' }),
    ).toBeDefined()
    await act(() => renderer.unmount())
  })
})
