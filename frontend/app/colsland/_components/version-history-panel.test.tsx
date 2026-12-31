import { afterAll, beforeAll, expect, mock, spyOn, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { NextIntlClientProvider } from '@/lib/i18n'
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
  setTimeout(() => resolve(), 0)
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
  const records = host.querySelector('[data-testid="history-records"]')
  return Array.from(records?.querySelectorAll('button') ?? []).filter(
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
    const position = host.querySelector('[data-testid="history-position"]')?.textContent ?? ''
    expect(position).toContain('1 / 4')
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
    expect(host.querySelector('[data-testid="history-position"]')?.textContent)
      .toContain('2 / 4')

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

test('restores a selected version and closes the panel on success', async () => {
  const rows = [{ id: '200', createdAt: Date.UTC(2026, 0, 2, 10, 4), metadata: { authors: [{ id: 'u', username: 'Ada' }] } }]
  const state = {
    mode: 'versions',
    displayed: { type: 'snapshot', id: '200' },
    history: { status: 'ready', data: rows },
    pending: false,
    restoring: false,
    nextCursor: null,
  }
  const restore = mock(async () => ({ status: 'done' }))
  const onClose = mock(() => undefined)
  const controller = {
    store: { subscribe: () => () => undefined, state },
    list: async () => ({ status: 'ok' }),
    select: async () => ({ status: 'ok' }),
    loadMore: async () => ({ status: 'ok' }),
    restore,
  }
  const confirm = spyOn(window, 'confirm').mockReturnValue(true)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <VersionHistoryPanel controller={controller as never} canRestore onClose={onClose} />
      </NextIntlClientProvider>,
    ))
    await act(async () => { (host.querySelector('[data-testid="history-restore"]') as HTMLButtonElement).click() })
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(restore).toHaveBeenCalledWith('200')
    expect(onClose).toHaveBeenCalledTimes(1)
  } finally {
    confirm.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('reports restore and reload failures through the alert', async () => {
  const rows = [{ id: '200', createdAt: Date.UTC(2026, 0, 2, 10, 4), metadata: {} }]
  const state = {
    mode: 'versions',
    displayed: { type: 'snapshot', id: '200' },
    history: { status: 'ready', data: rows },
    pending: false,
    restoring: false,
    nextCursor: null,
  }
  let listCalls = 0
  const controller = {
    store: { subscribe: () => () => undefined, state },
    list: async () => { listCalls += 1; return listCalls === 1 ? { status: 'ok' } : Promise.reject(new Error('offline')) },
    select: async () => { throw new Error('select failed') },
    loadMore: async () => ({ status: 'ok' }),
    restore: async () => { throw new Error('restore failed') },
  }
  const confirm = spyOn(window, 'confirm').mockReturnValue(true)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <VersionHistoryPanel controller={controller as never} canRestore onClose={() => undefined} />
      </NextIntlClientProvider>,
    ))
    // Selecting a row can reject without crashing the panel.
    const row = host.querySelector('[data-testid="history-timeline"] button:not([role="switch"])') as HTMLButtonElement
    await act(async () => { row.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    // Restore rejection.
    await act(async () => { (host.querySelector('[data-testid="history-restore"]') as HTMLButtonElement).click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(host.querySelector('[role="alert"]')).not.toBeNull()
    // Retry uses the reload path and a rejected reload keeps the alert.
    await act(async () => { (host.querySelector('[role="alert"] button') as HTMLButtonElement).click(); await new Promise(resolve => setTimeout(resolve, 0)) })
    expect(listCalls).toBe(2)
    expect(host.querySelector('[role="alert"]')).not.toBeNull()
  } finally {
    confirm.mockRestore()
    await act(async () => root.unmount())
    host.remove()
  }
})

test('loads the next page when the timeline sentinel intersects', async () => {
  const rows = [{ id: '200', createdAt: Date.UTC(2026, 0, 2, 10, 4), metadata: {} }]
  const state = {
    mode: 'versions',
    displayed: { type: 'snapshot', id: '200' },
    history: { status: 'ready', data: rows },
    pending: false,
    restoring: false,
    nextCursor: 'next-page',
  }
  const loadMore = mock(async () => ({ status: 'ok' }))
  const controller = {
    store: { subscribe: () => () => undefined, state },
    list: async () => ({ status: 'ok' }),
    select: async () => ({ status: 'ok' }),
    loadMore,
    restore: async () => ({ status: 'done' }),
  }
  const callbacks: IntersectionObserverCallback[] = []
  const original = globalThis.IntersectionObserver
  class FakeObserver {
    constructor(callback: IntersectionObserverCallback) { callbacks.push(callback) }
    observe() {}
    disconnect() {}
    unobserve() {}
    takeRecords() { return [] }
    root = null
    rootMargin = ''
    thresholds = []
  }
  ;(globalThis as { IntersectionObserver?: unknown }).IntersectionObserver = FakeObserver
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(
      <NextIntlClientProvider locale="en" timeZone="UTC" messages={platformMessages}>
        <VersionHistoryPanel controller={controller as never} canRestore onClose={() => undefined} />
      </NextIntlClientProvider>,
    ))
    expect(callbacks.length).toBeGreaterThan(0)
    await act(async () => {
      callbacks[0]!([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver)
      await new Promise(resolve => setTimeout(resolve, 0))
    })
    expect(loadMore).toHaveBeenCalledTimes(1)
  } finally {
    ;(globalThis as { IntersectionObserver?: unknown }).IntersectionObserver = original
    await act(async () => root.unmount())
    host.remove()
  }
})
