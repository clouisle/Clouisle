import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from 'next-intl'
import {
  createVersioning,
  type VersionDisplay,
  type VersioningController,
  type VersionSnapshot,
  type VersionViewAdapter,
  type VersionStorage,
} from '@blocknote/core/extensions'
import platformMessages from '@/i18n/en/platform.json'
import { VersionHistoryPanel } from './version-history-panel'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' })
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

const snapshots: VersionSnapshot[] = [
  {
    id: '200',
    createdAt: Date.UTC(2026, 0, 2, 10, 4),
    metadata: { authors: [{ id: 'user-1', username: 'Ada' }] },
  },
  {
    id: '150',
    createdAt: Date.UTC(2026, 0, 2, 9, 50),
    metadata: { authors: [{ id: 'user-2', username: 'Lin' }] },
  },
  {
    id: '100',
    createdAt: Date.UTC(2026, 0, 2, 9, 10),
    metadata: { authors: [{ id: 'user-2', username: 'Lin' }] },
  },
]

interface Harness {
  controller: VersioningController
  displays: VersionDisplay<string, never>[]
}

/**
 * Uses the real versioning controller with a recording view so the test
 * observes exactly what the panel asks the document preview to render:
 * a plain target, or a target plus a comparison baseline.
 */
function createHarness(history: VersionSnapshot[] = snapshots): Harness {
  const displays: VersionDisplay<string, never>[] = []
  const adapter: VersionViewAdapter<string> = {
    supportsComparison: true,
    open: () => ({
      current: { content: 'current content', capturedAt: Date.UTC(2026, 0, 2, 11, 0) },
      show: display => {
        displays.push(display)
      },
      close: () => undefined,
    }),
  }
  const storage: VersionStorage<string> = {
    list: async () => ({ ok: true, value: { snapshots: history } }),
    getContent: async id => ({ ok: true, value: `content of ${id}` }),
  }
  const versioning = createVersioning({ adapter, storage, setReadOnly: () => undefined })
  versioning.open()
  return {
    controller: versioning as unknown as VersioningController,
    displays,
  }
}

interface Mounted extends Harness {
  host: HTMLDivElement
  root: Root
}

async function settle() {
  const { promise, resolve } = Promise.withResolvers<void>()
  setTimeout(resolve, 0)
  await act(async () => {
    await promise
  })
}

async function mountPanel(history: VersionSnapshot[] = snapshots): Promise<Mounted> {
  const harness = createHarness(history)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  await act(async () => {
    root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <VersionHistoryPanel
          controller={harness.controller}
          canRestore
          onClose={() => undefined}
        />
      </NextIntlClientProvider>,
    )
  })
  // The panel loads history when it mounts.
  await settle()
  return { ...harness, host, root }
}

async function unmountPanel({ host, root }: Mounted) {
  await act(async () => root.unmount())
  host.remove()
}

async function withPanel(run: (mounted: Mounted) => Promise<void>) {
  const mounted = await mountPanel()
  try {
    await run(mounted)
  } finally {
    await unmountPanel(mounted)
  }
}

async function click(element: Element | null | undefined) {
  expect(element).not.toBeNull()
  await act(async () => {
    element!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await settle()
}

/** The published versioning state, narrowed to the open history preview. */
function versionsState(controller: VersioningController) {
  const state = controller.store.state
  if (state.mode !== 'versions') throw new Error('version history is not open')
  return state
}

/** Timeline buttons without the "Show changes" switch. */
function timelineRecords(host: HTMLElement): HTMLButtonElement[] {
  const timeline = host.querySelector('[data-testid="history-timeline"]')
  return Array.from(timeline?.querySelectorAll('button') ?? []).filter(
    button => button.getAttribute('role') !== 'switch',
  )
}

function changesSwitch(host: HTMLElement): Element | null {
  return host.querySelector('[data-testid="history-timeline"] [role="switch"]')
}

/**
 * Clicks the visible "Show changes" label text. The label forwards activation
 * to the switch's checkbox, matching how a user flips the control; clicking
 * the switch span itself would also trigger Base UI's synthetic reset in
 * happy-dom and toggle twice.
 */
function changesToggle(host: HTMLElement): Element | null {
  return host.querySelector('[data-testid="history-timeline"] label > span:first-child')
}

test('opening the history panel shows current without a comparison', async () => {
  await withPanel(async ({ controller, displays, host }) => {
    const toolbar = host.querySelector('[data-testid="history-toolbar"]')?.textContent ?? ''
    expect(toolbar).toContain('Record 1/4')
    expect(timelineRecords(host)[0]?.textContent).toContain('Current version')
    const state = versionsState(controller)
    expect(state.displayed).toEqual({ type: 'current' })
    expect(state.compareTo).toBeUndefined()
    // Nothing asked the preview for a baseline, so no change marks are drawn.
    expect(displays.filter(display => display.comparison)).toHaveLength(0)
  })
})

test('selecting a historical version still compares it with the older version', async () => {
  await withPanel(async ({ controller, displays, host }) => {
    await click(timelineRecords(host)[1])
    expect(versionsState(controller).displayed).toEqual({ type: 'snapshot', id: '200' })
    expect(versionsState(controller).compareTo).toBe('150')
    expect(displays[displays.length - 1]?.comparison?.content).toBe('content of 150')
    expect(host.querySelector('[data-testid="history-toolbar"]')?.textContent)
      .toContain('Record 2/4')

    // Turning the switch off keeps the selected version but removes the marks.
    await click(changesToggle(host))
    expect(changesSwitch(host)?.getAttribute('aria-checked')).toBe('false')
    expect(displays[displays.length - 1]?.comparison).toBeUndefined()
    expect(versionsState(controller).compareTo).toBeUndefined()

    await click(changesToggle(host))
    expect(changesSwitch(host)?.getAttribute('aria-checked')).toBe('true')
    expect(versionsState(controller).compareTo).toBe('150')
  })
})

test('selecting current after a diff clears the comparison, whatever the switch says', async () => {
  await withPanel(async ({ controller, displays, host }) => {
    // Build a visible diff first.
    await click(timelineRecords(host)[1])
    expect(versionsState(controller).compareTo).toBe('150')

    // Return to current with the switch on: the preview gets no baseline.
    await click(timelineRecords(host)[0])
    expect(versionsState(controller).displayed).toEqual({ type: 'current' })
    expect(versionsState(controller).compareTo).toBeUndefined()
    expect(displays[displays.length - 1]?.comparison).toBeUndefined()

    // Turning the switch off and on cannot re-introduce marks on current.
    await click(changesToggle(host))
    expect(changesSwitch(host)?.getAttribute('aria-checked')).toBe('false')
    await click(changesToggle(host))
    expect(changesSwitch(host)?.getAttribute('aria-checked')).toBe('true')
    expect(versionsState(controller).compareTo).toBeUndefined()

    // Selecting current again while the switch is on is still raw.
    await click(timelineRecords(host)[0])
    expect(versionsState(controller).compareTo).toBeUndefined()
    expect(displays[displays.length - 1]?.target).toEqual({ type: 'current' })
    expect(displays[displays.length - 1]?.comparison).toBeUndefined()
    expect(displays.filter(display => display.comparison && display.target.type === 'current'))
      .toHaveLength(0)
  })
})

test('a single edit session still requests its own baseline for comparison', async () => {
  const mounted = await mountPanel([{
    id: '200',
    createdAt: Date.UTC(2026, 0, 2, 10, 4),
    metadata: { kind: 'operation', operation_group_id: 'group-1' },
  }])
  try {
    await click(timelineRecords(mounted.host)[1])
    expect(versionsState(mounted.controller).displayed).toEqual({ type: 'snapshot', id: '200' })
    expect(versionsState(mounted.controller).compareTo).toBe('200')
    expect(mounted.displays.at(-1)?.comparison).toBeDefined()
  } finally {
    await unmountPanel(mounted)
  }
})
