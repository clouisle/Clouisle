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

test('running an agent submits its block text via the composer bar and hides the bar after sending', async () => {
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
    // Inline chip stays clean without embedded run/toggle buttons.
    expect(host.querySelector('[data-agent-mention-run]')).toBeNull()
    expect(host.querySelector('[data-agent-mention-toggle]')).toBeNull()

    const block = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="block-1"]')!
    await act(async () => { block.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(block.dataset.agentComposerActive).toBe('true')
    const bar = host.querySelector<HTMLElement>('[data-agent-composer-bar]')
    expect(bar).not.toBeNull()
    expect(bar?.textContent).toContain('Starts on send')
    expect(host.querySelector('[data-agent-composer-mode-trigger]')).toBeNull()

    const sendBtn = host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')!
    expect(sendBtn.disabled).toBe(false)
    await act(async () => { sendBtn.click(); sendBtn.click() })
    expect(request).toHaveBeenCalledTimes(1)
    expect(request.mock.calls[0]?.[2]).toMatchObject({
      agent_id: 'agent-1', block_id: 'block-1', mention_id: 'mention-1',
      instruction: 'Summarize this document',
    })
    expect(document.querySelector('.colsland-agent-run-dialog')).toBeNull()
    await act(async () => finish({ task_id: 'task-1', status: 'queued' }))
    // Once executed, the composer bar and card styling disappear.
    expect(host.querySelector('[data-agent-composer-bar]')).toBeNull()
    expect(block.dataset.agentComposerActive).toBeUndefined()
  } finally {
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('running an agent without block text disables the send button and does not submit', async () => {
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
    const block = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="block-1"]')!
    await act(async () => { block.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    const sendBtn = host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')
    expect(sendBtn).not.toBeNull()
    expect(sendBtn!.disabled).toBe(true)
    await act(async () => sendBtn!.click())
    expect(request).not.toHaveBeenCalled()
  } finally {
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('existing agent mentions render clean @label without inline avatar or logo', async () => {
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
    const first = host.querySelector<HTMLElement>('[data-agent-id="agent-1"]')!
    const second = host.querySelector<HTMLElement>('[data-agent-id="agent-2"]')!
    expect(first.querySelector('.colsland-agent-mention-avatar')).toBeNull()
    expect(first.querySelector('img')).toBeNull()
    expect(first.textContent).toBe('@Agent')
    expect(second.querySelector('.colsland-agent-mention-avatar')).toBeNull()
    expect(second.textContent).toBe('@Writer')
  } finally {
    agents.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('outermost @agent always starts a new chat while indented follow-up continues inside the thread flatly', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const getTask = spyOn(colslandApi, 'getDocumentAgentTask').mockResolvedValue({
    id: 'task-prev',
    status: 'completed',
    agent_id: 'agent-1',
    agent_name: 'Agent',
    instruction: 'Summarize the Q4 roadmap goals clearly',
    can_view_chat: true,
    can_manage: true,
  })
  const request = spyOn(colslandApi, 'createDocumentAgentTask').mockImplementation(async (_p, _d, input) => ({
    task_id: `task-${input.block_id}`,
    status: 'queued',
    result_block_id: input.result_block_id,
  }))
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          {
            id: 'thread-root',
            type: 'toggleListItem',
            content: [
              { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-1', label: 'Agent' } },
              { type: 'text', text: ' First question', styles: {} },
            ],
            children: [
              { id: 'prev-task-block', type: 'agentTask', props: { taskId: 'task-prev' } },
              { id: 'followup-block', type: 'paragraph', content: [
                { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-2', label: 'Agent' } },
                { type: 'text', text: ' Follow up question', styles: {} },
              ] },
            ],
          },
          { id: 'fresh-block', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'mention-3', label: 'Agent' } },
            { type: 'text', text: ' Outermost new topic', styles: {} },
          ] },
        ]} />
      </NextIntlClientProvider>,
    ))

    // 1. Indented follow-up inside thread-root automatically continues task-prev
    const followupBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="followup-block"]')!
    const prevBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="prev-task-block"]')!
    await act(async () => { followupBlock.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })

    const bar = host.querySelector<HTMLElement>('[data-agent-composer-bar]')!
    expect(bar.dataset.agentComposerMode).toBe('continue')
    expect(host.querySelector('[data-agent-composer-mode-trigger]')).toBeNull()
    expect(host.querySelector('[data-agent-composer-mode-text]')?.textContent).toContain('Continues “Summarize the Q4 roadmap…')
    expect(prevBlock.dataset.agentComposerParent).toBe('true')

    // Sending inside thread attaches reply FLAT as sibling (no nested toggleListItem!)
    await act(async () => { host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')!.click() })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })
    expect(request).toHaveBeenCalledTimes(1)
    expect(request.mock.calls[0]?.[2]).toMatchObject({
      agent_id: 'agent-1',
      block_id: 'followup-block',
      parent_task_id: 'task-prev',
    })
    const followupAfter = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="followup-block"]')!
    expect(followupAfter.querySelector('[data-content-type="toggleListItem"]')).toBeNull()
    expect(host.querySelector('[data-agent-composer-bar]')).toBeNull()
    const replyBlockId = request.mock.calls[0]?.[2]?.result_block_id
    const threadRootEl = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="thread-root"]')!
    expect(threadRootEl.querySelector(`[data-node-type="blockContainer"][data-id="${replyBlockId}"]`)).not.toBeNull()

    // Collapsing the root thread chevron toggles the entire thread
    const fold = threadRootEl.querySelector<HTMLButtonElement>('.bn-toggle-button')!
    const open = fold.getAttribute('aria-expanded')
    await act(async () => fold.click())
    expect(fold.getAttribute('aria-expanded')).toBe(open === 'true' ? 'false' : 'true')

    // 2. Outermost block is ALWAYS a new conversation (no parent_task_id)
    const freshBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="fresh-block"]')!
    await act(async () => { freshBlock.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })
    expect(host.querySelector('[data-agent-composer-bar]')?.dataset.agentComposerMode).toBe('new')
    expect(host.querySelector('[data-agent-composer-mode-text]')?.textContent).toBe('Starts on send')

    // Cmd/Ctrl+Enter submits from the editor
    const editorEl = host.querySelector<HTMLElement>('.bn-editor')!
    await act(async () => {
      editorEl.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true }))
    })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })
    expect(request).toHaveBeenCalledTimes(2)
    expect(request.mock.calls[1]?.[2]?.parent_task_id).toBeUndefined()
  } finally {
    getTask.mockRestore()
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('multi-agent block deduplicates mentions, preserves inline @label in instruction, and triggers tasks concurrently', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const agents = spyOn(colslandApi, 'listAgents').mockResolvedValue([
    { id: 'link-a', agent_id: 'agent-a', name: 'Product', icon: 'P', status: 'published', visibility: 'team', created_at: '' },
    { id: 'link-b', agent_id: 'agent-b', name: 'Engineer', icon: 'E', status: 'published', visibility: 'team', created_at: '' },
  ])
  const request = spyOn(colslandApi, 'createDocumentAgentTask').mockImplementation(async (_p, _d, input) => ({
    task_id: `task-${input.agent_id}`,
    status: 'queued',
    result_block_id: input.result_block_id,
  }))
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          { id: 'multi-block', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-a', mentionId: 'm-a1', label: 'Product' } },
            { type: 'text', text: ' ', styles: {} },
            { type: 'agentMention', props: { agentId: 'agent-b', mentionId: 'm-b1', label: 'Engineer' } },
            { type: 'text', text: ' ', styles: {} },
            { type: 'agentMention', props: { agentId: 'agent-a', mentionId: 'm-a2', label: 'Product' } },
            { type: 'text', text: ' Review plan with ', styles: {} },
            { type: 'agentMention', props: { agentId: 'agent-b', mentionId: 'm-b2', label: 'Engineer' } },
          ] },
        ]} />
      </NextIntlClientProvider>,
    ))
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20))
    })
    const block = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="multi-block"]')!
    await act(async () => { block.dispatchEvent(new MouseEvent('click', { bubbles: true })) })

    const bar = host.querySelector<HTMLElement>('[data-agent-composer-bar]')!
    expect(bar.dataset.agentComposerCount).toBe('2')
    expect(bar.textContent).toContain('Product, Engineer')

    await act(async () => { host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')!.click() })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20))
    })

    // Duplicate @Product is deduplicated; only 2 requests fire
    expect(request).toHaveBeenCalledTimes(2)
    const callA = request.mock.calls.find(c => c[2].agent_id === 'agent-a')![2]
    const callB = request.mock.calls.find(c => c[2].agent_id === 'agent-b')![2]
    expect(callA.result_block_id).not.toBe(callB.result_block_id)
    // Leading mentions omitted; inline mention inside sentence preserved as @Engineer
    expect(callA.instruction).toBe('Review plan with @Engineer')
    expect(callB.instruction).toBe('Review plan with @Engineer')

    // Both task blocks inserted under the single toggleListItem anchor
    const updatedBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="multi-block"]')!
    expect(updatedBlock.querySelector('[data-content-type="toggleListItem"]')).not.toBeNull()
    expect(updatedBlock.querySelector(`[data-node-type="blockContainer"][data-id="${callA.result_block_id}"]`)).not.toBeNull()
    expect(updatedBlock.querySelector(`[data-node-type="blockContainer"][data-id="${callB.result_block_id}"]`)).not.toBeNull()
    expect(host.querySelector('[data-agent-composer-bar]')).toBeNull()
  } finally {
    agents.mockRestore()
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('follow-up after a multi-agent block matches each agent own task and handles partial continue mode', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const agents = spyOn(colslandApi, 'listAgents').mockResolvedValue([
    { id: 'link-a', agent_id: 'agent-a', name: 'Alpha', icon: 'A', status: 'published', visibility: 'team', created_at: '' },
    { id: 'link-b', agent_id: 'agent-b', name: 'Beta', icon: 'B', status: 'published', visibility: 'team', created_at: '' },
    { id: 'link-c', agent_id: 'agent-c', name: 'Gamma', icon: 'G', status: 'published', visibility: 'team', created_at: '' },
  ])
  const getTask = spyOn(colslandApi, 'getDocumentAgentTask').mockImplementation(async (_p, _d, taskId) => {
    if (taskId === 'task-a') {
      return { id: 'task-a', status: 'completed', agent_id: 'agent-a', agent_name: 'Alpha', instruction: 'Alpha question', can_view_chat: true, can_manage: true }
    }
    return { id: 'task-b', status: 'completed', agent_id: 'agent-b', agent_name: 'Beta', instruction: 'Beta question', can_view_chat: true, can_manage: true }
  })
  const request = spyOn(colslandApi, 'createDocumentAgentTask').mockImplementation(async (_p, _d, input) => ({
    task_id: `next-${input.agent_id}`,
    status: 'queued',
    result_block_id: input.result_block_id,
  }))
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          {
            id: 'multi-anchor',
            type: 'toggleListItem',
            content: [{ type: 'text', text: 'First multi turn', styles: {} }],
            children: [
              { id: 'res-a', type: 'agentTask', props: { taskId: 'task-a' } },
              { id: 'res-b', type: 'agentTask', props: { taskId: 'task-b' } },
              { id: 'follow-ac', type: 'paragraph', content: [
                { type: 'agentMention', props: { agentId: 'agent-a', mentionId: 'm-ac-1', label: 'Alpha' } },
                { type: 'agentMention', props: { agentId: 'agent-c', mentionId: 'm-ac-2', label: 'Gamma' } },
                { type: 'text', text: ' Continue and invite Gamma', styles: {} },
              ] },
            ],
          },
        ]} />
      </NextIntlClientProvider>,
    ))
    const followBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="follow-ac"]')!
    const resABlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="res-a"]')!
    const resBBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="res-b"]')!

    await act(async () => { followBlock.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 30))
    })

    // Only res-a is highlighted (Alpha matched, Gamma is fresh, Beta wasn't mentioned)
    expect(resABlock.dataset.agentComposerParent).toBe('true')
    expect(resBBlock.dataset.agentComposerParent).toBeUndefined()
    expect(host.querySelector('[data-agent-composer-mode-text]')?.textContent).toContain('Alpha continues, Gamma starts fresh')

    await act(async () => { host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')!.click() })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 30))
    })
    expect(request).toHaveBeenCalledTimes(2)
    const callA = request.mock.calls.find(c => c[2].agent_id === 'agent-a')![2]
    const callC = request.mock.calls.find(c => c[2].agent_id === 'agent-c')![2]
    expect(callA.parent_task_id).toBe('task-a')
    expect(callC.parent_task_id).toBeUndefined()
    // Follow-up stays flat inside multi-anchor (no nested toggleListItem)
    const followAfter = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="follow-ac"]')!
    expect(followAfter.querySelector('[data-content-type="toggleListItem"]')).toBeNull()
  } finally {
    agents.mockRestore()
    getTask.mockRestore()
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('multi-agent partial failure still inserts succeeded task blocks and keeps UX consistent', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const request = spyOn(colslandApi, 'createDocumentAgentTask').mockImplementation(async (_p, _d, input) => {
    if (input.agent_id === 'agent-b') {
      throw new Error('network error')
    }
    return {
      task_id: 'task-ok',
      status: 'queued',
      result_block_id: input.result_block_id,
    }
  })
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          { id: 'partial-block', type: 'paragraph', content: [
            { type: 'agentMention', props: { agentId: 'agent-a', mentionId: 'm-ok', label: 'Alpha' } },
            { type: 'agentMention', props: { agentId: 'agent-b', mentionId: 'm-fail', label: 'Beta' } },
            { type: 'text', text: ' Check this', styles: {} },
          ] },
        ]} />
      </NextIntlClientProvider>,
    ))
    const block = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="partial-block"]')!
    await act(async () => { block.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => { host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')!.click() })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 30))
    })
    expect(request).toHaveBeenCalledTimes(2)
    const updatedBlock = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="partial-block"]')!
    expect(updatedBlock.querySelector('[data-content-type="agentTask"]')).not.toBeNull()
    expect(host.querySelector('[data-agent-composer-bar]')).toBeNull()
  } finally {
    request.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('Shift+Enter on a selected agentTask reply creates a follow-up block below it inside the thread', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const getTask = spyOn(colslandApi, 'getDocumentAgentTask').mockResolvedValue({
    id: 'task-shift',
    status: 'completed',
    agent_id: 'agent-1',
    agent_name: 'Writer',
    instruction: 'Explain this poem',
    can_view_chat: true,
    can_manage: true,
  })
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <RichEditor documentId="document-1" projectId="project-1" initialContent={[
          {
            id: 'shift-thread-root',
            type: 'toggleListItem',
            content: [
              { type: 'agentMention', props: { agentId: 'agent-1', mentionId: 'm-s1', label: 'Writer' } },
              { type: 'text', text: ' Explain this poem', styles: {} },
            ],
            children: [
              { id: 'shift-task-block', type: 'agentTask', props: { taskId: 'task-shift' } },
            ],
          },
        ]} />
      </NextIntlClientProvider>,
    ))
    const taskBlockEl = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="shift-task-block"]')!
    taskBlockEl.classList.add('ProseMirror-selectednode')
    const editorEl = host.querySelector<HTMLElement>('.bn-editor')!
    await act(async () => {
      editorEl.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true }))
    })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })
    const threadRootEl = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="shift-thread-root"]')!
    const composerBar = host.querySelector<HTMLElement>('[data-agent-composer-bar]')
    expect(composerBar).not.toBeNull()
    expect(composerBar?.dataset.agentComposerMode).toBe('continue')
    expect(host.querySelector('[data-agent-composer-mode-text]')?.textContent).toContain('Continues “Explain this poem”')
    expect(threadRootEl.querySelector('[data-agent-composer-active="true"]')).not.toBeNull()
  } finally {
    getTask.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})
