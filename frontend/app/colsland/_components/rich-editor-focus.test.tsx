import { afterAll, beforeAll, expect, spyOn, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import platformMessages from '@/i18n/en/platform.json'
import type { BlockNoteEditor } from '@blocknote/core'
import { RichEditor } from './rich-editor'
import { colslandApi } from '@/lib/api/colsland'

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

test('marks only the active block and clears the mark on blur', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(<NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}><RichEditor documentId="document-1" /></NextIntlClientProvider>))
    const editable = host.querySelector<HTMLElement>('.bn-editor')!
    await act(async () => editable.focus())
    const first = host.querySelector('[data-colsland-focused-block]')
    expect(first?.querySelector(':scope > .bn-block > .bn-block-content')).not.toBeNull()
    const id = first?.getAttribute('data-id')
    await act(async () => editable.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true })))
    expect(host.querySelectorAll('[data-colsland-focused-block]')).toHaveLength(1)
    expect(host.querySelector('[data-colsland-focused-block]')?.getAttribute('data-id')).not.toBe(id)
    await act(async () => editable.blur())
    expect(host.querySelector('[data-colsland-focused-block]')).toBeNull()
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})


test('Ctrl+Z undoes the last edit without leaving the editor', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  let editor: BlockNoteEditor | null = null
  try {
    await act(async () =>
      root.render(
        <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
          <RichEditor
            documentId="document-undo"
            onEditorReady={value => {
              editor = value
            }}
          />
        </NextIntlClientProvider>,
      ),
    )
    const current = editor as BlockNoteEditor | null
    if (!current) throw new Error('editor missing')
    await act(async () => {
      current.insertInlineContent('abc')
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).toContain('abc')

    await act(async () => {
      current.prosemirrorView.focus()
      current.domElement.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'z',
          code: 'KeyZ',
          ctrlKey: true,
          bubbles: true,
          cancelable: true,
        }),
      )
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).not.toContain('abc')

    // Cmd+Z (the macOS modifier) must behave the same way.
    await act(async () => {
      current.insertInlineContent('def')
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    await act(async () => {
      current.prosemirrorView.focus()
      current.domElement.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'z',
          code: 'KeyZ',
          metaKey: true,
          bubbles: true,
          cancelable: true,
        }),
      )
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).not.toContain('def')
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})


test('undo also works when focus has fallen back to the page body', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  let editor: BlockNoteEditor | null = null
  try {
    await act(async () =>
      root.render(
        <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
          <RichEditor
            documentId="document-undo-body"
            onEditorReady={value => {
              editor = value
            }}
          />
        </NextIntlClientProvider>,
      ),
    )
    const current = editor as BlockNoteEditor | null
    if (!current) throw new Error('editor missing')
    await act(async () => {
      current.insertInlineContent('ghi')
    })
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).toContain('ghi')

    // Focus loss used to leave shortcuts without a listener.
    current.domElement.blur()
    expect(document.activeElement).toBe(document.body)
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'z',
        code: 'KeyZ',
        metaKey: true,
        bubbles: true,
        cancelable: true,
      }),
    )
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(current.prosemirrorView.state.doc.textContent).not.toContain('ghi')
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})

test('running an agent submits its block text immediately and ignores repeated clicks while pending', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  let finish!: (value: Awaited<ReturnType<typeof colslandApi.createDocumentAgentTask>>) => void
  const request = spyOn(colslandApi, 'createDocumentAgentTask').mockImplementation(
    () => new Promise(resolve => { finish = resolve }),
  )
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          { id: 'block-1', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-1', label: 'Agent' } },
            { type: 'text', text: ' Summarize this document ', styles: {} },
          ] },
        ]} />
      </NextIntlClientProvider>,
    ))
    const button = host.querySelector<HTMLElement>('[data-agent-mention-run]')
    expect(button).not.toBeNull()
    await act(async () => { button!.click(); button!.click() })
    expect(request).toHaveBeenCalledTimes(1)
    expect(request.mock.calls[0]?.[2]).toMatchObject({
      agent_id: 'agent-1', block_id: 'block-1', mention_id: 'mention-1',
      instruction: 'Summarize this document',
    })
    expect(document.querySelector('.colsland-agent-run-dialog')).toBeNull()
    await act(async () => finish({ task_id: 'task-1', status: 'queued' }))
  } finally {
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('running an agent without block text does not submit a task', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const request = spyOn(colslandApi, 'createDocumentAgentTask')
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          { id: 'block-1', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-1', label: 'Agent' } },
          ] },
        ]} />
      </NextIntlClientProvider>,
    ))
    const button = host.querySelector<HTMLElement>('[data-agent-mention-run]')
    expect(button).not.toBeNull()
    await act(async () => button!.click())
    expect(request).not.toHaveBeenCalled()
  } finally {
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('existing agent mentions display project icons and handle image failure', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const agents = spyOn(colslandApi, 'listAgents').mockResolvedValue([
    { id: 'link-1', agent_id: 'agent-1', name: 'Agent', icon: '/logo.png', status: 'published', visibility: 'team', created_at: '' },
    { id: 'link-2', agent_id: 'agent-2', name: 'Writer', icon: '🤖', status: 'published', visibility: 'team', created_at: '' },
  ])
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[{
          id: 'block-1', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-1', label: 'Agent' } },
            { type: 'agentMention', props: { agentId: 'agent-2', mentionId: 'mention-2', label: 'Writer' } },
          ],
        }]} />
      </NextIntlClientProvider>,
    ))
    const first = host.querySelector<HTMLElement>('[data-agent-id="agent-1"] .colsland-agent-mention-avatar')!
    const second = host.querySelector<HTMLElement>('[data-agent-id="agent-2"] .colsland-agent-mention-avatar')!
    const logo = first.querySelector('img')!
    expect(logo.getAttribute('src')).toBe('/logo.png')
    const surface = host.querySelector<HTMLElement>('.bn-editor')!
    await act(async () => surface.focus())
    expect(host.querySelector('[data-agent-id="agent-1"] img')).toBe(logo)
    await act(async () => surface.blur())
    expect(host.querySelector('[data-agent-id="agent-1"] img')).toBe(logo)
    expect(second.textContent).toBe('🤖')
    await act(async () => first.querySelector('img')!.dispatchEvent(new Event('error')))
    expect(first.textContent).toBe('A')
  } finally {
    agents.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('running an agent immediately after a completed task of the same agent reuses parent_task_id, and skips when separated by text', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const getTask = spyOn(colslandApi, 'getDocumentAgentTask').mockResolvedValue({
    id: 'task-prev',
    status: 'completed',
    agent_id: 'agent-1',
    agent_name: 'Agent',
    can_view_chat: true,
    can_manage: true,
  })
  const request = spyOn(colslandApi, 'createDocumentAgentTask').mockResolvedValue({
    task_id: 'task-next',
    status: 'queued',
    result_block_id: 'res-next',
  })
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          { id: 'prev-task-block', type: 'agentTask', props: { taskId: 'task-prev' } },
          { id: 'empty-gap', type: 'paragraph', content: [] },
          { id: 'followup-block', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-2', label: 'Agent' } },
            { type: 'text', text: ' Follow up question', styles: {} },
          ] },
          { id: 'separator-text', type: 'paragraph', content: [
            { type: 'text', text: 'Some unrelated notes', styles: {} },
          ] },
          { id: 'fresh-block', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-3', label: 'Agent' } },
            { type: 'text', text: ' Fresh question', styles: {} },
          ] },
        ]} />
      </NextIntlClientProvider>,
    ))
    const buttons = host.querySelectorAll<HTMLElement>('[data-agent-mention-run]')
    expect(buttons.length).toBe(2)

    // Wait for async chip decoration to mark the follow-up chip as Continue
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20))
    })
    expect(buttons[0]!.textContent).toBe('Continue')
    expect(buttons[0]!.classList.contains('is-continue')).toBe(true)
    expect(buttons[1]!.textContent).toBe('Run')
    const toggleBtn = host.querySelector<HTMLElement>('[data-agent-mention-toggle]')
    expect(toggleBtn?.textContent).toBe('New chat')

    await act(async () => { buttons[0]!.click() })
    expect(request).toHaveBeenCalledTimes(1)
    expect(request.mock.calls[0]?.[2]).toMatchObject({
      agent_id: 'agent-1',
      block_id: 'followup-block',
      parent_task_id: 'task-prev',
    })
    const input = host.querySelector('[data-node-type="blockContainer"][data-id="followup-block"]')!
    expect(input.querySelector('[data-content-type="toggleListItem"]')).not.toBeNull()
    expect(input.querySelector('[data-node-type="blockContainer"][data-id="res-next"]')).not.toBeNull()
    const fold = input.querySelector<HTMLButtonElement>('.bn-toggle-button')!
    const open = fold.getAttribute('aria-expanded')
    await act(async () => fold.click())
    expect(fold.getAttribute('aria-expanded')).toBe(open === 'true' ? 'false' : 'true')

    // Toggle to New chat and verify parent_task_id is omitted
    const run = () => host.querySelector<HTMLElement>('[data-id="followup-block"] [data-agent-mention-run]')!
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 220))
    })
    await act(async () => { host.querySelector<HTMLElement>('[data-id="followup-block"] [data-agent-mention-toggle]')!.click() })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20))
    })
    expect(run().textContent).toBe('Run')
    expect(run().classList.contains('is-continue')).toBe(false)
    await act(async () => { run().click() })
    expect(request).toHaveBeenCalledTimes(2)
    expect(request.mock.calls[1]?.[2]?.parent_task_id).toBeUndefined()

    await act(async () => { buttons[1]!.click() })
    expect(request).toHaveBeenCalledTimes(3)
    expect(request.mock.calls[2]?.[2]?.parent_task_id).toBeUndefined()
  } finally {
    getTask.mockRestore()
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})
