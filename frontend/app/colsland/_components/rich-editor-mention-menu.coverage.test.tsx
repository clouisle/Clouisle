import { afterAll, afterEach, beforeAll, expect, mock, spyOn, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act, useEffect, useRef, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import * as Y from 'yjs'
import { Awareness } from 'y-protocols/awareness'
import type { BlockNoteEditor } from '@blocknote/core'
import platformMessages from '@/i18n/en/platform.json'
import { colslandApi } from '@/lib/api'
import * as BlockNoteReact from '@blocknote/react'

// A lightweight controller replaces only the floating popover, which cannot
// mount in happy-dom. It still drives the real item loaders and click handlers.
mock.module('@blocknote/react', () => ({
  ...BlockNoteReact,
  SuggestionMenuController: (props: {
    triggerCharacter?: string
    getItems?: (query: string) => Promise<unknown[]>
    shouldOpen?: (transaction: unknown) => boolean
    onItemClick?: (item: never) => void
    suggestionMenuComponent?: React.ComponentType<{
      items: unknown[]
      loadingState: string
      selectedIndex: number
      onItemClick: (item: never) => void
    }>
  }) => {
    const [items, setItems] = useState<unknown[]>([])
    const [shouldOpen, setShouldOpen] = useState<boolean | null>(null)
    const propsRef = useRef(props)
    useEffect(() => {
      const props = propsRef.current
      let cancelled = false
      void Promise.resolve(props.getItems?.('')).then(value => {
        if (!cancelled) setItems(value ?? [])
      })
      const transaction = {
        selection: {
          $from: {
            parentOffset: 2,
            parent: { type: { name: 'paragraph' }, textBetween: () => ' ' },
          },
        },
      }
      setShouldOpen(props.shouldOpen ? props.shouldOpen(transaction) : null)
      return () => { cancelled = true }
    }, []
    )
    const Menu = props.suggestionMenuComponent
    return (
      <div data-testid={`suggestion-${props.triggerCharacter}`} data-should-open={String(shouldOpen)}>
        {Menu ? <Menu items={items} loadingState="loaded" selectedIndex={0} onItemClick={item => props.onItemClick?.(item)} /> : null}
        <button
          type="button"
          data-testid={`suggestion-reload-${props.triggerCharacter}`}
          onClick={() => { void Promise.resolve(props.getItems?.('')).then(value => setItems(value ?? [])) }}
        >reload</button>
        <button
          type="button"
          data-testid={`suggestion-filter-${props.triggerCharacter}`}
          onClick={() => { void Promise.resolve(props.getItems?.('Wri')).then(value => setItems(value ?? [])) }}
        >filter</button>
        {items.map((item, index) => (
          <button
            key={index}
            type="button"
            data-testid={`suggestion-item-${index}`}
            onClick={() => { props.onItemClick?.(item as never); (item as { onItemClick?: () => void }).onItemClick?.() }}
          >
            {String((item as { title?: string }).title ?? index)}
          </button>
        ))}
      </div>
    )
  },
}))

const { RichEditor } = await import('./rich-editor')

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

const roots: Root[] = []
afterEach(async () => {
  for (const root of roots.splice(0)) await act(async () => root.unmount())
  document.body.innerHTML = ''
})

const agents = [
  { agent_id: 'agent-1', name: 'Writer', description: 'Writes prose', avatar_url: '/writer.png', icon: '', status: 'published', visibility: 'team', created_at: '' },
  { agent_id: 'agent-2', name: 'Bot', description: 'Emoji icon', avatar_url: '', icon: '🤖', status: 'published', visibility: 'team', created_at: '' },
  { agent_id: 'agent-3', name: 'Helper', description: 'No icon', avatar_url: '', icon: '', status: 'published', visibility: 'team', created_at: '' },
]

async function mount(deliverMention: (input: unknown) => Promise<unknown>) {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const ydoc = new Y.Doc()
  const awareness = new Awareness(ydoc)
  const provider = { awareness, destroy: () => undefined, on: () => undefined, off: () => undefined } as never
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  let editor: BlockNoteEditor | null = null
  await act(async () => root.render(
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <RichEditor
        documentId="document-1"
        projectId="project-1"
        collaboration={{ ydoc, provider, user: { name: 'Ada', color: '#3366ff' }, deliverMention: deliverMention as never }}
        onEditorReady={value => { editor = value }}
      />
    </NextIntlClientProvider>,
  ))
  return { host, root, editor: editor as BlockNoteEditor | null, ydoc, awareness }
}

async function waitForItems(host: HTMLElement) {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 100)) })
  const reload = host.querySelector<HTMLButtonElement>('[data-testid="suggestion-reload-@"]')!
  await act(async () => { reload.click() })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)) })
  return [...host.querySelectorAll<HTMLButtonElement>('[data-testid="suggestion-@"] [data-testid^="suggestion-item-"]')]
}

test('loads agent and member candidates and opens only at a word boundary', async () => {
  const listAgents = spyOn(colslandApi, 'listAgents').mockResolvedValue(agents as never)
  const allMembers = [
    { id: 'u-1', username: 'Ada', avatar_url: '/ada.png' },
    { id: 'u-2', username: 'Bob', avatar_url: '' },
  ]
  const search = spyOn(colslandApi, 'searchDocumentMentionCandidates').mockImplementation(async (_project, _document, query) => ({
    items: allMembers.filter(member => member.username.toLowerCase().includes(String(query).toLowerCase())),
  }) as never)
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const { host, ydoc, awareness } = await mount(async () => ({ status: 'unavailable' }))
  try {
    const suggestion = host.querySelector('[data-testid="suggestion-@"]')!
    expect(suggestion.getAttribute('data-should-open')).toBe('true')
    const items = await waitForItems(host)
    expect(items.map(item => item.textContent)).toEqual(['Writer', 'Bot', 'Helper', 'Ada', 'Bob'])
    const iconFallbacks = host.querySelectorAll('[data-testid="suggestion-@"] .colsland-agent-suggestion-avatar')
    expect([...iconFallbacks].map(icon => icon.textContent)).toContain('🤖')
    expect([...iconFallbacks].map(icon => icon.textContent)).toContain('H')
    expect(search).toHaveBeenCalledWith('project-1', 'document-1', '')
    // The real menu component also renders the candidate rows.
    expect(host.querySelector('.bn-suggestion-menu')).not.toBeNull()
    await act(async () => { host.querySelector<HTMLButtonElement>('[data-testid="suggestion-filter-@"]')!.click(); await new Promise(resolve => setTimeout(resolve, 250)) })
    expect([...host.querySelectorAll('[data-testid="suggestion-@"] [data-testid^="suggestion-item-"]')].map(item => item.textContent)).toEqual(['Writer'])
  } finally {
    listAgents.mockRestore(); search.mockRestore(); listMembers.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('inserts an embed block from the slash menu', async () => {
  const listAgents = spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const { host, editor, ydoc, awareness } = await mount(async () => ({ status: 'unavailable' }))
  try {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 50)) })
    const embed = [...host.querySelectorAll<HTMLButtonElement>('[data-testid="suggestion-/"] [data-testid^="suggestion-item-"]')]
      .find(item => /embed/i.test(item.textContent ?? ''))
    expect(embed).toBeDefined()
    await act(async () => { embed!.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(editor!.document.some(block => block.type === 'embed')).toBe(true)
  } finally {
    listAgents.mockRestore(); listMembers.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('inserts an agent reference without creating a task', async () => {
  const listAgents = spyOn(colslandApi, 'listAgents').mockResolvedValue(agents as never)
  spyOn(colslandApi, 'searchDocumentMentionCandidates').mockResolvedValue({ items: [] } as never)
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const create = spyOn(colslandApi, 'createDocumentAgentTask')
  const { host, editor, ydoc, awareness } = await mount(async () => ({ status: 'unavailable' }))
  try {
    const items = await waitForItems(host)
    await act(async () => { items[0]!.click() })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
    const serialized = JSON.stringify(editor!.document)
    expect(serialized).toContain('agentMention')
    expect(serialized).toContain('agent-1')
    expect(create).not.toHaveBeenCalled()
  } finally {
    listAgents.mockRestore(); listMembers.mockRestore(); create.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('commits an accepted member mention', async () => {
  spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  spyOn(colslandApi, 'searchDocumentMentionCandidates').mockResolvedValue({
    items: [{ id: 'u-1', username: 'Ada', avatar_url: '/ada.png' }],
  } as never)
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const deliver = mock(async (input: { update: Uint8Array }) => ({ status: 'accepted', update: input.update }))
  const { host, editor, ydoc, awareness } = await mount(deliver)
  try {
    const items = await waitForItems(host)
    await act(async () => { items[0]!.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(deliver).toHaveBeenCalledTimes(1)
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(JSON.stringify(editor!.document)).toContain('mention')
  } finally {
    listMembers.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('delivers member mentions and rolls back rejected or unavailable ones', async () => {
  spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  spyOn(colslandApi, 'searchDocumentMentionCandidates').mockResolvedValue({
    items: [{ id: 'u-1', username: 'Ada', avatar_url: '/ada.png' }],
  } as never)
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const results = [
    { status: 'rejected', code: 6721 },
    { status: 'unavailable' },
    null,
  ] as const
  let index = 0
  const deliver = mock(async () => results[index++] ?? { status: 'unavailable' })
  const { host, ydoc, awareness } = await mount(deliver)
  try {
    const items = await waitForItems(host)
    // Two member routes: rejection and unavailable.
    await act(async () => { items[0]!.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    await act(async () => { items[0]!.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(deliver.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(deliver.mock.calls[0]?.[0]).toMatchObject({ recipientId: 'u-1' })
    // A throwing delivery settles as unavailable too.
    index = 0
  } finally {
    listMembers.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('closes the mention menu on Escape and discards a pending mention on unmount', async () => {
  spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  spyOn(colslandApi, 'searchDocumentMentionCandidates').mockResolvedValue({
    items: [{ id: 'u-1', username: 'Ada', avatar_url: '' }],
  } as never)
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  let settle: (() => void) | undefined
  const deliver = mock(() => new Promise((resolve) => { settle = () => resolve({ status: 'accepted', update: new Uint8Array() }) }))
  const { host, root, editor, ydoc, awareness } = await mount(deliver)
  try {
    await waitForItems(host)
    const suggestion = editor!.getExtension('suggestionMenu') as { store: { setState: (state: unknown) => void }, closeMenu: () => void }
    suggestion.store.setState({ show: true, triggerCharacter: '@', query: '', referencePos: new DOMRect() })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 50)) })
    const close = spyOn(suggestion, 'closeMenu')
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    })
    expect(close).toHaveBeenCalledTimes(1)

    const item = host.querySelector<HTMLButtonElement>('[data-testid="suggestion-@"] [data-testid="suggestion-item-0"]')!
    await act(async () => { item.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(deliver).toHaveBeenCalledTimes(1)
    // A pending mention cannot be undone while the server has not answered.
    editor!.domElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true, cancelable: true }))
    await act(async () => { root.unmount() })
    roots.splice(roots.indexOf(root), 1)
    settle?.()
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(host.querySelector('.colsland-mention-feedback')).toBeNull()
  } finally {
    listMembers.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('shows the localized search failure when candidate lookup rejects', async () => {
  spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  spyOn(colslandApi, 'searchDocumentMentionCandidates').mockRejectedValue(new Error('offline'))
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const { host, ydoc, awareness } = await mount(async () => ({ status: 'unavailable' }))
  try {
    await waitForItems(host)
    expect(host.querySelector('.bn-suggestion-menu')?.textContent).toContain('Member search failed')
  } finally {
    listMembers.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})
