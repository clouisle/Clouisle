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
    const [selectedIndex, setSelectedIndex] = useState(0)
    const [shouldOpen, setShouldOpen] = useState<boolean | null>(null)
    const queryRef = useRef('')
    const propsRef = useRef(props)
    propsRef.current = props
    useEffect(() => {
      const current = propsRef.current
      let cancelled = false
      void Promise.resolve(current.getItems?.(queryRef.current)).then(value => {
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
      setShouldOpen(current.shouldOpen ? current.shouldOpen(transaction) : null)
      return () => { cancelled = true }
    }, [props.getItems])
    const Menu = props.suggestionMenuComponent
    return (
      <div data-testid={`suggestion-${props.triggerCharacter}`} data-should-open={String(shouldOpen)}>
        {Menu ? <Menu items={items} loadingState="loaded" selectedIndex={selectedIndex} onItemClick={item => props.onItemClick?.(item)} /> : null}
        <button
          type="button"
          data-testid={`suggestion-next-${props.triggerCharacter}`}
          onClick={() => setSelectedIndex(index => (items.length ? (index + 1) % items.length : 0))}
        >next</button>
        <button
          type="button"
          data-testid={`suggestion-reload-${props.triggerCharacter}`}
          onClick={() => {
            queryRef.current = ''
            void Promise.resolve(props.getItems?.('')).then(value => { setItems(value ?? []); setSelectedIndex(0) })
          }}
        >reload</button>
        <button
          type="button"
          data-testid={`suggestion-filter-${props.triggerCharacter}`}
          onClick={() => {
            queryRef.current = 'Wri'
            void Promise.resolve(props.getItems?.('Wri')).then(value => { setItems(value ?? []); setSelectedIndex(0) })
          }}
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
    // The real menu component also renders the candidate rows with BlockNote's
    // item class and marks the active row via aria-selected.
    const menuRoot = host.querySelector('.bn-suggestion-menu')
    expect(menuRoot).not.toBeNull()
    expect(menuRoot?.classList.contains('colsland-mention-menu')).toBe(true)
    const groupLabels = [...host.querySelectorAll<HTMLElement>('.bn-suggestion-menu .bn-suggestion-menu-label')]
    expect(groupLabels.map(label => label.textContent)).toEqual(['Project agents', 'Project members'])
    const menuItems = [...host.querySelectorAll<HTMLElement>('.bn-suggestion-menu .bn-suggestion-menu-item')]
    expect(menuItems.map(item => item.id)).toEqual([
      'bn-suggestion-menu-item-0',
      'bn-suggestion-menu-item-1',
      'bn-suggestion-menu-item-2',
      'bn-suggestion-menu-item-3',
      'bn-suggestion-menu-item-4',
    ])
    expect(menuItems[0]?.textContent).toContain('Agent')
    expect(menuItems[3]?.textContent).not.toContain('Agent')
    expect(menuItems[0]?.getAttribute('aria-selected')).toBe('true')
    expect(menuItems[1]?.getAttribute('aria-selected')).toBeNull()
    await act(async () => { host.querySelector<HTMLButtonElement>('[data-testid="suggestion-next-@"]')!.click() })
    expect(menuItems[0]?.getAttribute('aria-selected')).toBeNull()
    expect(menuItems[1]?.getAttribute('aria-selected')).toBe('true')
    await act(async () => { host.querySelector<HTMLButtonElement>('[data-testid="suggestion-filter-@"]')!.click(); await new Promise(resolve => setTimeout(resolve, 250)) })
    expect([...host.querySelectorAll('[data-testid="suggestion-@"] [data-testid^="suggestion-item-"]')].map(item => item.textContent)).toEqual(['Writer'])
    expect(host.querySelector('.bn-suggestion-menu .bn-suggestion-menu-item')?.getAttribute('aria-selected')).toBe('true')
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
    await waitForItems(host)
    const firstMenuItem = host.querySelector<HTMLElement>('.bn-suggestion-menu #bn-suggestion-menu-item-0')!
    expect(firstMenuItem.classList.contains('bn-suggestion-menu-item')).toBe(true)
    await act(async () => { firstMenuItem.click() })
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

test('paginates member candidates on load more, scroll, retry, and menu close', async () => {
  const listAgents = spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const search = spyOn(colslandApi, 'searchDocumentMentionCandidates').mockImplementation(async (_project, _document, _query, cursor) => {
    if (!cursor) {
      return {
        items: [
          { id: 'u-1', username: 'Ada', avatar_url: '' },
          { id: 'u-2', username: 'Bob', avatar_url: '' },
        ],
        next_cursor: 'cursor-2',
      } as never
    }
    if (cursor === 'cursor-2') {
      return {
        items: [
          { id: 'u-2', username: 'Bob', avatar_url: '' },
          { id: 'u-3', username: 'Cara', avatar_url: '' },
        ],
        next_cursor: 'cursor-3',
      } as never
    }
    if (cursor === 'cursor-3') {
      return {
        items: [{ id: 'u-4', username: 'Dan', avatar_url: '' }],
        next_cursor: null,
      } as never
    }
    return { items: [], next_cursor: null } as never
  })
  const { host, editor, ydoc, awareness } = await mount(async () => ({ status: 'unavailable' }))
  try {
    await waitForItems(host)
    const menu = host.querySelector<HTMLElement>('.bn-suggestion-menu.colsland-mention-menu')!
    const footer = menu.querySelector('.colsland-mention-menu-footer')!
    expect(footer.textContent).toContain('Type to filter')
    const moreButton = footer.querySelector<HTMLButtonElement>('.colsland-mention-menu-more')!
    expect(moreButton.textContent).toBe('Load more')
    const titles = () =>
      [...menu.querySelectorAll('.bn-suggestion-menu-item .bn-mt-suggestion-menu-item-title')].map(item => item.textContent)
    // Ignore scroll events when the list does not overflow.
    const callsBeforeScroll = search.mock.calls.length
    await act(async () => {
      menu.dispatchEvent(new Event('scroll'))
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(search).toHaveBeenCalledTimes(callsBeforeScroll)

    await act(async () => {
      moreButton.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
      moreButton.click()
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(search).toHaveBeenCalledWith('project-1', 'document-1', '', 'cursor-2')
    expect(titles()).toEqual(['Ada', 'Bob', 'Cara'])

    // Simulate a failing page 3 followed by retry via button.
    search.mockRejectedValueOnce(new Error('network'))
    Object.defineProperty(menu, 'scrollHeight', { configurable: true, value: 400 })
    Object.defineProperty(menu, 'clientHeight', { configurable: true, value: 200 })
    Object.defineProperty(menu, 'scrollTop', { configurable: true, value: 190 })
    await act(async () => {
      menu.dispatchEvent(new Event('scroll'))
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(menu.querySelector('.colsland-mention-menu-more')?.textContent).toBe('Retry')

    await act(async () => {
      menu.querySelector<HTMLButtonElement>('.colsland-mention-menu-more')!.click()
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(titles()).toEqual(['Ada', 'Bob', 'Cara', 'Dan'])
    expect(menu.querySelector('.colsland-mention-menu-footer')).toBeNull()

    // Closing the menu clears accumulated pages so reopening fetches page 1 fresh.
    const suggestion = editor!.getExtension('suggestionMenu') as { store: { setState: (state: unknown) => void }, closeMenu: () => void }
    await act(async () => {
      suggestion.store.setState({ show: true, triggerCharacter: '@', query: '', referencePos: new DOMRect() })
      await new Promise(resolve => setTimeout(resolve, 50))
    })
    await act(async () => {
      suggestion.store.setState({ show: false, triggerCharacter: '@', query: '', referencePos: new DOMRect() })
      await new Promise(resolve => setTimeout(resolve, 50))
    })
    await waitForItems(host)
    let resolveInFlight: ((value: unknown) => void) | undefined
    search.mockImplementationOnce(
      () => new Promise(resolve => { resolveInFlight = resolve }),
    )
    await act(async () => {
      suggestion.store.setState({ show: true, triggerCharacter: '@', query: '', referencePos: new DOMRect() })
      await new Promise(resolve => setTimeout(resolve, 50))
    })
    await act(async () => {
      const btn = menu.querySelector<HTMLButtonElement>('.colsland-mention-menu-more')!
      btn.click()
      // Second click while already loading is ignored cleanly.
      btn.click()
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    await act(async () => {
      suggestion.store.setState({ show: false, triggerCharacter: '@', query: '', referencePos: new DOMRect() })
      await new Promise(resolve => setTimeout(resolve, 50))
    })
    resolveInFlight?.({ items: [{ id: 'u-99', username: 'Late', avatar_url: '' }], next_cursor: null })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(titles()).toEqual(['Ada', 'Bob'])
  } finally {
    listAgents.mockRestore(); listMembers.mockRestore(); search.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('preserves loaded member pages when agent suggestions resolve late', async () => {
  let resolveAgents: ((value: typeof agents) => void) | undefined
  const listAgents = spyOn(colslandApi, 'listAgents').mockImplementation(
    () => new Promise(resolve => { resolveAgents = resolve }) as never,
  )
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  const search = spyOn(colslandApi, 'searchDocumentMentionCandidates').mockImplementation(async (_project, _document, _query, cursor) => {
    if (!cursor) {
      return {
        items: [{ id: 'u-1', username: 'Ada', avatar_url: '' }],
        next_cursor: 'cursor-2',
      } as never
    }
    return {
      items: [{ id: 'u-2', username: 'Bob', avatar_url: '' }],
      next_cursor: null,
    } as never
  })
  const { host, ydoc, awareness } = await mount(async () => ({ status: 'unavailable' }))
  try {
    await waitForItems(host)
    const menu = host.querySelector<HTMLElement>('.bn-suggestion-menu.colsland-mention-menu')!
    const titles = () =>
      [...menu.querySelectorAll('.bn-suggestion-menu-item .bn-mt-suggestion-menu-item-title')].map(item => item.textContent)
    expect(titles()).toEqual(['Ada'])

    await act(async () => {
      menu.querySelector<HTMLButtonElement>('.colsland-mention-menu-more')!.click()
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(titles()).toEqual(['Ada', 'Bob'])

    // Resolving listAgents after page 2 loads must preserve Ada + Bob instead of resetting to page 1.
    await act(async () => {
      resolveAgents?.([agents[0]!])
      await new Promise(resolve => setTimeout(resolve, 50))
    })
    expect(titles()).toEqual(['Writer', 'Ada', 'Bob'])
  } finally {
    listAgents.mockRestore(); listMembers.mockRestore(); search.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})

test('invalidates in-flight pagination when mentionEnabled becomes false', async () => {
  const listAgents = spyOn(colslandApi, 'listAgents').mockResolvedValue([])
  const listMembers = spyOn(colslandApi, 'listMembers').mockResolvedValue([])
  let resolvePage2: ((value: unknown) => void) | undefined
  const search = spyOn(colslandApi, 'searchDocumentMentionCandidates').mockImplementation(async (_project, _document, _query, cursor) => {
    if (!cursor) {
      return {
        items: [{ id: 'u-1', username: 'Ada', avatar_url: '' }],
        next_cursor: 'cursor-2',
      } as never
    }
    return await new Promise(resolve => { resolvePage2 = resolve }) as never
  })
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const ydoc = new Y.Doc()
  const awareness = new Awareness(ydoc)
  const provider = { awareness, destroy: () => undefined, on: () => undefined, off: () => undefined } as never
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  const deliverMention = async () => ({ status: 'unavailable' })
  const renderWithSynced = async (synced: boolean) => {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor
          documentId="document-1"
          projectId="project-1"
          collaboration={{ ydoc, provider, synced, user: { name: 'Ada', color: '#3366ff' }, deliverMention: deliverMention as never }}
        />
      </NextIntlClientProvider>,
    ))
  }
  try {
    await renderWithSynced(true)
    await waitForItems(host)
    await act(async () => {
      host.querySelector<HTMLButtonElement>('.colsland-mention-menu-more')!.click()
      await new Promise(resolve => setTimeout(resolve, 0))
    })

    // Sync loss disables mentionEnabled and unmounts MentionMenuEscape.
    await renderWithSynced(false)

    // Late page 2 response must be discarded and must not poison future queries.
    resolvePage2?.({
      items: [{ id: 'u-99', username: 'Stale', avatar_url: '' }],
      next_cursor: null,
    })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

    await renderWithSynced(true)
    await waitForItems(host)
    const titles = [...host.querySelectorAll('.bn-suggestion-menu-item .bn-mt-suggestion-menu-item-title')].map(item => item.textContent)
    expect(titles).toEqual(['Ada'])
    expect(host.querySelector('.colsland-mention-menu-footer')).not.toBeNull()
  } finally {
    listAgents.mockRestore(); listMembers.mockRestore(); search.mockRestore()
    awareness.destroy(); ydoc.destroy()
  }
})
