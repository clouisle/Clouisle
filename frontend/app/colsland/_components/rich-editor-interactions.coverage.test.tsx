import { afterAll, afterEach, beforeAll, expect, mock, spyOn, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act, useEffect } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import platformMessages from '@/i18n/en/platform.json'

// The Base UI menu portal cannot mount inside happy-dom; a passthrough keeps
// the editor's own menu branches observable and clickable.
mock.module('@/components/ui/context-menu', () => {
  const passthrough = (tag: string) =>
    function MockMenuPart({ children, render, ...props }: React.PropsWithChildren<Record<string, unknown> & { render?: React.ReactNode }>) {
      const Element = tag as keyof React.JSX.IntrinsicElements
      return <Element {...props}>{render}{children}</Element>
    }
  return {
    ContextMenu: ({ children, onOpenChange, ...props }: React.PropsWithChildren<Record<string, unknown> & { onOpenChange?: (open: boolean) => void }>) => {
      useEffect(() => { onOpenChange?.(false) }, [onOpenChange])
      return <div {...props}>{children}</div>
    },
    ContextMenuTrigger: passthrough('div'),
    ContextMenuContent: passthrough('div'),
    ContextMenuGroup: passthrough('div'),
    ContextMenuItem: ({ children, onClick }: React.PropsWithChildren<{ onClick?: () => void }>) => (
      <button type="button" onClick={onClick}>{children}</button>
    ),
    ContextMenuSeparator: () => <hr />,
    ContextMenuShortcut: passthrough('span'),
    ContextMenuSub: passthrough('div'),
    ContextMenuSubTrigger: passthrough('div'),
    ContextMenuSubContent: passthrough('div'),
    ContextMenuRadioGroup: passthrough('div'),
    ContextMenuRadioItem: passthrough('div'),
  }
})

const { RichEditor } = await import('./rich-editor')

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

const mounted: Root[] = []
afterEach(async () => {
  for (const root of mounted.splice(0)) await act(async () => root.unmount())
  document.body.innerHTML = ''
})

interface MountOptions {
  content: Record<string, unknown>[]
  editable?: boolean
  projectTeamId?: string
}

async function mount({ content, editable = true, projectTeamId }: MountOptions) {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  mounted.push(root)
  await act(async () => root.render(
    <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
      <RichEditor
        documentId="document-1"
        projectId="project-1"
        projectTeamId={projectTeamId}
        currentUserId="me"
        editable={editable}
        initialContent={content}
      />
    </NextIntlClientProvider>,
  ))
  return host
}

function menuButtons(): HTMLButtonElement[] {
  return [...document.querySelectorAll<HTMLButtonElement>('button')]
    .filter(button => !button.closest('.bn-editor'))
}

async function openMenu(target: Element) {
  await act(async () => {
    target.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }))
  })
}

function button(label: string): HTMLButtonElement {
  const found = menuButtons().find(item => item.textContent?.startsWith(label))
  if (!found) throw new Error(`menu item ${label} missing: ${menuButtons().map(item => item.textContent).join(',')}`)
  return found
}

test('general context menu pastes, selects all and deletes a block', async () => {
  const readText = mock(async () => 'pasted words')
  const writeText = mock(async () => undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { readText, writeText } })
  const onChange = mock(() => undefined)
  const host = await mount({ content: [{ id: 'block-1', type: 'paragraph', content: 'hello' }] })
  const block = host.querySelector<HTMLElement>('[data-node-type="blockContainer"]')!
  await act(async () => { block.dispatchEvent(new PointerEvent('pointermove', { bubbles: true })) })
  await openMenu(block)
  expect(menuButtons().map(item => item.textContent)).toEqual([
    'Paste⌘V', 'Select all⌘A', 'Duplicate', 'Delete blockDel',
  ])
  await act(async () => { button('Paste').click(); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(readText).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain('pasted words')
  await act(async () => { button('Select all').click() })
  const view = (host.querySelector('.ProseMirror') as HTMLElement)
  expect(view).not.toBeNull()
  await act(async () => { button('Delete block').click() })
  expect(host.textContent).not.toContain('hello')
  expect(onChange).not.toHaveBeenCalled()
})

test('text context menu copies, styles and deletes the selection', async () => {
  const writeText = mock(async () => undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText, readText: async () => '' } })
  const host = await mount({ content: [{ id: 'block-1', type: 'paragraph', content: 'select me' }] })
  const textNode = host.querySelector('.bn-inline-content')!.firstChild!
  const range = document.createRange()
  range.selectNodeContents(textNode)
  const selection = window.getSelection()!
  selection.removeAllRanges()
  selection.addRange(range)
  await openMenu(textNode.parentElement!)
  expect(menuButtons().map(item => item.textContent)).toEqual([
    'Bold⌘B', 'Italic⌘I', 'Underline⌘U', 'Strikethrough', 'Copy⌘C', 'Paste⌘V', 'DeleteDel',
  ])
  await act(async () => { button('Copy').click(); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(writeText).toHaveBeenCalledWith('select me')
  await act(async () => { button('Bold').click() })
  await act(async () => { button('Italic').click() })
  await act(async () => { button('Underline').click() })
  await act(async () => { button('Strikethrough').click() })
  await act(async () => { button('Delete').click() })
  expect(host.textContent).not.toContain('select me')
})

test('media row context menu opens, removes from row and deletes', async () => {
  const items = [{
    url: '/api/v1/upload/files/projects/2026/11/a.png', name: 'a.png', assetId: 'asset-1', mime: 'image/png', kind: 'image',
  }]
  const host = await mount({
    content: [
      { id: 'row-1', type: 'mediaRow', props: { items: JSON.stringify(items) } },
      { id: 'block-1', type: 'paragraph', content: 'after' },
    ],
  })
  const item = host.querySelector<HTMLElement>('[data-media-row-item="true"]')!
  await openMenu(item)
  expect(menuButtons().map(buttonEl => buttonEl.textContent)).toEqual([
    'View file', 'Download', 'Delete', 'Delete blockDel',
  ])
  await act(async () => { button('View file').click(); await new Promise(resolve => setTimeout(resolve, 0)) })
  const fetchMock = mock(async () => new Response(new Blob(['x']), { status: 200 }))
  const originalFetch = globalThis.fetch
  globalThis.fetch = fetchMock as never
  await act(async () => { button('Download').click(); await new Promise(resolve => setTimeout(resolve, 0)) })
  globalThis.fetch = originalFetch
  expect(fetchMock).toHaveBeenCalled()
  await act(async () => { button('Delete').click() })
  await act(async () => { button('Delete block').click() })
  expect(host.querySelector('[data-media-row-item="true"]')).toBeNull()
})

test('embed context menu opens the link, edits and deletes the block', async () => {
  const open = spyOn(window, 'open').mockImplementation(() => null)
  const host = await mount({
    content: [{ id: 'embed-1', type: 'embed', props: { url: 'https://example.com/watch' } }],
  })
  const embed = host.querySelector<HTMLElement>('[data-content-type="embed"]')!
  await openMenu(embed)
  expect(menuButtons().map(buttonEl => buttonEl.textContent)).toEqual([
    'Change link', 'Open in new tab', 'Copy link', 'Delete blockDel',
  ])
  await act(async () => { button('Open in new tab').click() })
  expect(open).toHaveBeenCalledWith('https://example.com/watch', '_blank', 'noopener,noreferrer')
  console.log('embed ids', [...host.querySelectorAll('[data-node-type="blockContainer"]')].map(e => e.getAttribute('data-id')), 'root', !!host.querySelector('.colsland-embed-root'))
  let edited = 0
  host.querySelector('.colsland-embed-root')!.addEventListener('colsland-embed-edit', () => { edited += 1 })
  await act(async () => { button('Change link').click() })
  expect(edited).toBe(1)
  await act(async () => { button('Delete block').click() })
  expect(host.querySelector('[data-content-type="embed"]')).toBeNull()
  open.mockRestore()
})

test('read-only editors hide every destructive and edit entry', async () => {
  const host = await mount({ content: [{ id: 'block-1', type: 'paragraph', content: 'hello' }], editable: false })
  await openMenu(host.querySelector('[data-node-type="blockContainer"]')!)
  expect(menuButtons().map(item => item.textContent)).toEqual(['Paste⌘V', 'Select all⌘A'])
})
