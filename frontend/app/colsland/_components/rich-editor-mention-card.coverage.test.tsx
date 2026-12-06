import { afterAll, afterEach, beforeAll, expect, spyOn, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import { toast } from 'sonner'
import platformMessages from '@/i18n/en/platform.json'
import { colslandApi, imApi } from '@/lib/api'
import { OPEN_CONVERSATION_EVENT, type OpenConversationDetail } from '@/lib/im/open-conversation'
import { RichEditor } from './rich-editor'

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

const roots: Root[] = []
afterEach(async () => {
  for (const root of roots.splice(0)) await act(async () => root.unmount())
  document.body.innerHTML = ''
  localStorage.clear()
})

const members = [
  { user_id: 'u-owner', username: 'Olga', avatar_url: '/api/v1/upload/olga.png', role: 'owner' },
  { user_id: 'u-editor', username: 'Ed', avatar_url: '', role: 'editor' },
  { user_id: 'u-viewer', username: 'Vic', avatar_url: '', role: 'viewer' },
]

function content() {
  return [{
    id: 'block-1',
    type: 'paragraph',
    content: [
      { type: 'mention', props: { mentionId: 'm-owner', userId: 'u-owner', label: 'Olga' } },
      { type: 'mention', props: { mentionId: 'm-editor', userId: 'u-editor', label: 'Ed' } },
      { type: 'mention', props: { mentionId: 'm-viewer', userId: 'u-viewer', label: 'Vic' } },
      { type: 'text', text: ' hello', styles: {} },
    ],
  }]
}

async function mount() {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  await act(async () => root.render(
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <RichEditor
        documentId="document-1"
        projectId="project-1"
        projectTeamId="team-1"
        projectTeamName="Design"
        currentUserId="me"
        initialContent={content()}
      />
    </NextIntlClientProvider>,
  ))
  return host
}

function card(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[role="dialog"]')
}

function chip(userId: string): HTMLElement {
  return document.querySelector<HTMLElement>(`.colsland-mention[data-user-id="${userId}"]`)!
}

async function openCard(userId: string) {
  await act(async () => { chip(userId).dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
}

test('hydrates member avatars and shows each role on the profile card', async () => {
  const list = spyOn(colslandApi, 'listMembers').mockResolvedValue(members as never)
  const host = await mount()
  try {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)) })
    expect(chip('u-owner').querySelector('img')?.getAttribute('src')).toBe('/api/v1/upload/olga.png')
    // No avatar URL falls back to the first letter of the name.
    expect(chip('u-editor').querySelector('.colsland-mention-chip-avatar')?.textContent).toBe('E')

    await openCard('u-owner')
    expect(card()?.textContent).toContain('Olga')
    expect(card()?.textContent).toContain('Design · Owner')
    await act(async () => { window.dispatchEvent(new Event('resize')) })

    // Clicking the same chip toggles the card closed.
    await openCard('u-owner')
    expect(card()).toBeNull()

    await openCard('u-editor')
    expect(card()?.textContent).toContain('Design · Editor')
    await openCard('u-viewer')
    expect(card()?.textContent).toContain('Design · Viewer')

    // Scrolling keeps the card anchored instead of dismissing it.
    await act(async () => { window.dispatchEvent(new Event('scroll')) })
    expect(card()).not.toBeNull()
  } finally {
    list.mockRestore()
    expect(host.querySelector('.bn-editor')).not.toBeNull()
  }
})

test('refreshes hydrated avatars and clears a card whose chip vanished', async () => {
  const list = spyOn(colslandApi, 'listMembers').mockResolvedValue(members as never)
  await mount()
  try {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)) })
    const ownerAvatar = chip('u-owner').querySelector('.colsland-mention-chip-avatar')!
    ownerAvatar.querySelector('img')!.setAttribute('src', '/stale.png')
    chip('u-owner').append(document.createElement('span'))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)) })
    expect(ownerAvatar.querySelector('img')?.getAttribute('src')).toBe('/api/v1/upload/olga.png')

    const editorAvatar = chip('u-editor').querySelector('.colsland-mention-chip-avatar')!
    editorAvatar.append(document.createElement('img'))
    chip('u-editor').append(document.createElement('span'))
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)) })
    expect(editorAvatar.querySelector('img')).toBeNull()
    expect(editorAvatar.textContent).toBe('E')

    await openCard('u-owner')
    chip('u-owner').remove()
    await act(async () => { window.dispatchEvent(new Event('scroll')); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(card()).toBeNull()
  } finally { list.mockRestore() }
})

test('dismisses the card on an outside click or Escape', async () => {
  const list = spyOn(colslandApi, 'listMembers').mockResolvedValue(members as never)
  await mount()
  try {
    await openCard('u-owner')
    expect(card()).not.toBeNull()
    await act(async () => { document.body.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(card()).toBeNull()

    await openCard('u-editor')
    expect(card()).not.toBeNull()
    await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
    expect(card()).toBeNull()
  } finally { list.mockRestore() }
})

test('starts a direct conversation and closes the card', async () => {
  const list = spyOn(colslandApi, 'listMembers').mockResolvedValue(members as never)
  const create = spyOn(imApi, 'createDirectConversation').mockResolvedValue({ id: 'conversation-1' } as never)
  const opened: OpenConversationDetail[] = []
  const onOpen = (event: Event) => opened.push((event as CustomEvent<OpenConversationDetail>).detail)
  window.addEventListener(OPEN_CONVERSATION_EVENT, onOpen)
  await mount()
  try {
    await openCard('u-editor')
    const send = card()!.querySelector<HTMLButtonElement>('button')!
    await act(async () => { send.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(create).toHaveBeenCalledWith('team-1', 'u-editor', { silent: true })
    expect(opened).toEqual([{ conversationId: 'conversation-1', teamId: 'team-1' }])
    expect(card()).toBeNull()
  } finally {
    window.removeEventListener(OPEN_CONVERSATION_EVENT, onOpen)
    list.mockRestore()
    create.mockRestore()
  }
})

test('surfaces a failed conversation start and re-enables the card', async () => {
  const list = spyOn(colslandApi, 'listMembers').mockResolvedValue(members as never)
  const create = spyOn(imApi, 'createDirectConversation').mockRejectedValue(new Error('offline'))
  const error = spyOn(toast, 'error')
  await mount()
  try {
    await openCard('u-editor')
    const send = card()!.querySelector<HTMLButtonElement>('button')!
    await act(async () => { send.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(error.mock.calls.length).toBeGreaterThan(0)
    expect(card()).not.toBeNull()
    expect(card()!.querySelector<HTMLButtonElement>('button')!.disabled).toBe(false)
  } finally {
    list.mockRestore()
    create.mockRestore()
    error.mockRestore()
  }
})
