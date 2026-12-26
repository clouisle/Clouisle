import { afterAll, afterEach, beforeAll, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
import platformMessages from '@/i18n/en/platform.json'
import * as BlockNoteReact from '@blocknote/react'
import { SideMenuExtension } from '@blocknote/core/extensions'

const actualUseExtension = BlockNoteReact.useExtension
const actualUseExtensionState = BlockNoteReact.useExtensionState

const sideMenuControls = {
  freezeMenu: mock(() => undefined),
  unfreezeMenu: mock(() => undefined),
  blockDragStart: mock(() => undefined),
  blockDragEnd: mock(() => undefined),
  closeMenu: mock(() => undefined),
}

const fakeBlock = {
  id: 'image-1',
  type: 'image',
  props: { url: '/a.png', previewCentered: false, customBackgroundColor: '#ffffff', customTextColor: '#111111' },
}

mock.module('@blocknote/react', () => ({
  ...BlockNoteReact,
  useExtension: (extension: unknown) =>
    extension === SideMenuExtension ? sideMenuControls : actualUseExtension(extension as never),
  useExtensionState: (extension: unknown, options?: unknown) =>
    extension === SideMenuExtension
      ? fakeBlock
      : actualUseExtensionState(extension as never, options as never),
  SideMenu: ({ children }: React.PropsWithChildren) => (
    <div data-testid="side-menu">{children}</div>
  ),
  AddBlockButton: () => <button type="button">Add block</button>,
  DragHandleMenu: ({ children }: React.PropsWithChildren) => <div data-testid="drag-menu">{children}</div>,
  SideMenuController: ({ sideMenu: Menu }: { sideMenu: React.ComponentType }) => {
    const [, force] = useState(0)
    return (
      <div data-testid="side-menu-controller">
        <button type="button" data-testid="side-menu-rerender" onClick={() => force(value => value + 1)}>rerender</button>
        <Menu />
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
        initialContent={[
          { id: 'image-1', type: 'image', props: { url: '/a.png', previewCentered: false, customBackgroundColor: '#ffffff', customTextColor: '#111111' } },
          { id: 'block-2', type: 'paragraph', content: 'text' },
        ]}
      />
    </NextIntlClientProvider>,
  ))
  return host
}

function rerender(host: HTMLElement) {
  return act(async () => { host.querySelector<HTMLButtonElement>('[data-testid="side-menu-rerender"]')!.click() })
}

test('side menu palettes media colours and centers the block', async () => {
  const host = await mount()
  const image = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="image-1"]')!
  await act(async () => { image.dispatchEvent(new PointerEvent('pointermove', { bubbles: true })) })
  await rerender(host)
  const buttons = () => [...document.querySelectorAll<HTMLButtonElement>('button')]
  const paletteToggle = buttons().find(item => item.textContent?.trim() === 'Colors')
  expect(paletteToggle).toBeDefined()
  await act(async () => { paletteToggle!.click() })
  const preset = document.querySelector<HTMLButtonElement>('.colsland-color-palette button[aria-label="#fee2e2"]')!
  expect(preset).not.toBeNull()
  await act(async () => { preset.click() })
  
  const custom = document.querySelector<HTMLInputElement>('.colsland-color-palette input[type="color"]')!
  await act(async () => {
    custom.value = '#123456'
    custom.dispatchEvent(new Event('input', { bubbles: true }))
    custom.dispatchEvent(new Event('change', { bubbles: true }))
  })
  const reset = [...document.querySelectorAll<HTMLButtonElement>('.colsland-color-palette button')]
    .find(item => item.textContent?.trim() === 'Default')!
  await act(async () => { reset.click() })
  const alignToggle = buttons().find(item => item.textContent?.trim() === 'Alignment')
  expect(alignToggle).toBeDefined()
  await act(async () => { alignToggle!.click() })
  const center = buttons().find(item => item.getAttribute('aria-label') === 'Align center')
  expect(center).toBeDefined()
  await act(async () => { center!.click() })
  const right = buttons().find(item => item.getAttribute('aria-label') === 'Align right')
  await act(async () => { right!.click() })
  const left = buttons().find(item => item.getAttribute('aria-label') === 'Align left')
  await act(async () => { left!.click() })
  expect(host.querySelector('[data-testid="drag-menu"]')?.textContent).toContain('Image')
  const duplicate = buttons().find(item => item.textContent?.trim() === 'Duplicate')
  expect(duplicate).toBeDefined()
  await act(async () => { duplicate!.click() })
  expect(host.querySelectorAll('[data-node-type="blockContainer"]')).toHaveLength(3)
})

test('drag handle opens, drags and deletes the hovered block', async () => {
  const host = await mount()
  const image = host.querySelector<HTMLElement>('[data-node-type="blockContainer"][data-id="image-1"]')!
  await act(async () => { image.dispatchEvent(new PointerEvent('pointermove', { bubbles: true })) })
  await rerender(host)
  const button = host.querySelector<HTMLElement>('[data-testid="side-menu"] button[draggable], [data-testid="side-menu"] .bn-button')!
  await act(async () => {
    button.dispatchEvent(new DragEvent('dragstart', { bubbles: true }))
    button.dispatchEvent(new DragEvent('dragend', { bubbles: true }))
    button.click()
  })
  expect(sideMenuControls.blockDragStart).toHaveBeenCalled()
  expect(sideMenuControls.blockDragEnd).toHaveBeenCalled()
  await rerender(host)
  const remove = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="drag-menu"] button')]
    .find(item => item.textContent?.includes('Delete'))
  expect(remove).toBeDefined()
  await act(async () => { remove!.click() })
  expect(host.querySelector('[data-node-type="blockContainer"][data-id="image-1"]')).toBeNull()
})
