import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { documentSchema } from '@/lib/collab/document-schema'
import {
  extractIframeSource,
  insertPastedEmbed,
  insertPastedUrl,
  resolveEmbedUrl,
} from '@/lib/collab/embed-view'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

function settle(ms = 300): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms))
}

function mountEditor() {
  const editor = BlockNoteEditor.create({ schema: documentSchema })
  const host = document.createElement('div')
  document.body.append(host)
  editor.mount(host)
  return {
    editor,
    host,
    close() {
      editor.unmount()
      host.remove()
    },
  }
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    'value',
  )?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

test('provider URLs resolve to their player pages and unsafe schemes are rejected', () => {
  expect(resolveEmbedUrl('https://youtu.be/dQw4w9WgXcQ')).toBe(
    'https://www.youtube.com/embed/dQw4w9WgXcQ',
  )
  expect(resolveEmbedUrl('https://www.youtube.com/watch?v=dQw4w9WgXcQ')).toBe(
    'https://www.youtube.com/embed/dQw4w9WgXcQ',
  )
  expect(resolveEmbedUrl('https://vimeo.com/123456')).toBe(
    'https://player.vimeo.com/video/123456',
  )
  expect(
    resolveEmbedUrl('https://www.bilibili.com/video/BV1xx411c7mD'),
  ).toBe('https://player.bilibili.com/player.html?bvid=BV1xx411c7mD&autoplay=0')
  expect(resolveEmbedUrl('https://example.com/page?a=1')).toBe(
    'https://example.com/page?a=1',
  )
  expect(resolveEmbedUrl('javascript:alert(1)')).toBeNull()
  expect(resolveEmbedUrl('ftp://example.com/file')).toBeNull()
})

test('a known video URL shows a facade until the reader loads it', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [
        {
          type: 'embed',
          props: { url: 'https://www.bilibili.com/video/BV1xx411c7mD' },
        },
      ] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    expect(mounted.host.querySelector('.colsland-embed-card')).not.toBeNull()
    // Nothing from the third-party site is requested before the click.
    expect(mounted.host.querySelector('iframe')).toBeNull()
    expect(mounted.host.querySelector('.colsland-embed-url')?.textContent).toContain(
      'bilibili.com/video/BV1xx411c7mD',
    )

    mounted.host.querySelector<HTMLButtonElement>('.colsland-embed-button')!.click()
    await settle()

    const frame = mounted.host.querySelector('iframe')!
    expect(frame.getAttribute('src')).toBe(
      'https://player.bilibili.com/player.html?bvid=BV1xx411c7mD&autoplay=0',
    )
    expect(frame.getAttribute('sandbox')).toContain('allow-scripts')
    expect(frame.getAttribute('sandbox')).toContain('allow-same-origin')
    expect(frame.getAttribute('sandbox')).not.toContain('allow-top-navigation')
    expect(frame.getAttribute('loading')).toBe('lazy')
  } finally {
    mounted.close()
  }
})

test('an empty block accepts a URL and stays a facade', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed' }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    const input = mounted.host.querySelector<HTMLInputElement>('.colsland-embed-input')!
    setInputValue(input, 'https://example.com/page')
    await settle(50)
    mounted.host.querySelector<HTMLButtonElement>('.colsland-embed-button')!.click()
    await settle()
    expect(mounted.host.querySelector('.colsland-embed-card')).not.toBeNull()
    expect(mounted.host.querySelector('.colsland-embed-title')?.textContent).toBe(
      'example.com',
    )
    // Saving the URL still does not request the third-party page.
    expect(mounted.host.querySelector('iframe')).toBeNull()
  } finally {
    mounted.close()
  }
})

test('a javascript: URL is refused and cannot create an iframe', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed', props: { url: 'javascript:alert(1)' } }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    expect(mounted.host.querySelector('.colsland-embed-editor')).not.toBeNull()
    expect(mounted.host.querySelector('iframe')).toBeNull()
    mounted.host.querySelector<HTMLButtonElement>('.colsland-embed-button')!.click()
    await settle()
    expect(mounted.host.querySelector('iframe')).toBeNull()
    expect(mounted.host.querySelector('.colsland-embed-error')).not.toBeNull()
  } finally {
    mounted.close()
  }
})

test('iframe tags are accepted as embeds and unsafe sources are ignored', () => {
  const bilibili = '<iframe src="//player.bilibili.com/player.html?bvid=BV1xx411c7mD" allowfullscreen></iframe>'
  expect(extractIframeSource(bilibili)).toBe(
    'https://player.bilibili.com/player.html?bvid=BV1xx411c7mD',
  )
  expect(
    extractIframeSource("<iframe src='https://example.com/embed?a=1&amp;b=2'></iframe>"),
  ).toBe('https://example.com/embed?a=1&b=2')
  expect(extractIframeSource('<iframe src=javascript:alert(1)></iframe>')).toBeNull()
  expect(extractIframeSource('https://example.com')).toBeNull()
})

test('pasting an iframe tag creates an embed block with its source', () => {
  const mounted = mountEditor()
  try {
    const inserted = insertPastedEmbed(mounted.editor, {
      getData: (type) =>
        type === 'text/html'
          ? '<iframe src="https://player.bilibili.com/player.html?bvid=BV1xx411c7mD"></iframe>'
          : '',
    })
    expect(inserted).toBe(true)
    const embed = mounted.editor.document.find((block) => block.type === 'embed')
    expect(embed?.props).toMatchObject({
      url: 'https://player.bilibili.com/player.html?bvid=BV1xx411c7mD',
      title: '',
    })

    const insertedPlain = insertPastedEmbed(mounted.editor, {
      getData: (type) =>
        type === 'text/plain' ? '<iframe src="https://example.com/page"></iframe>' : '',
    })
    expect(insertedPlain).toBe(true)
    expect(insertPastedEmbed(mounted.editor, { getData: () => 'plain text' })).toBe(false)
  } finally {
    mounted.close()
  }
})

test('a bare URL pasted on an empty line becomes an embed block', async () => {
  const mounted = mountEditor()
  try {
    await settle()
    const inserted = insertPastedUrl(mounted.editor, {
      getData: (type) =>
        type === 'text/plain' ? 'https://macked.app/page/3' : '',
    })
    expect(inserted).toBe(true)
    const embed = mounted.editor.document.find((block) => block.type === 'embed')
    expect(embed?.props).toMatchObject({ url: 'https://macked.app/page/3' })
    await settle()
    expect(mounted.host.querySelector('.colsland-embed-card')).not.toBeNull()
    expect(mounted.host.querySelector('.colsland-embed-button')).not.toBeNull()
  } finally {
    mounted.close()
  }
})

test('URLs pasted inside text or with unsafe schemes keep their text behaviour', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertInlineContent('See ')
    expect(
      insertPastedUrl(mounted.editor, {
        getData: () => 'https://macked.app/page/3',
      }),
    ).toBe(false)
    expect(
      insertPastedUrl(mounted.editor, {
        getData: () => 'See https://example.com/page',
      }),
    ).toBe(false)
    expect(
      insertPastedUrl(mounted.editor, { getData: () => 'javascript:alert(1)' }),
    ).toBe(false)
    expect(
      insertPastedUrl(mounted.editor, { getData: () => 'ftp://example.com/file' }),
    ).toBe(false)
  } finally {
    mounted.close()
  }
})

test('the URL field keeps its mouse handling inside the editor', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed' }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    const input = mounted.host.querySelector<HTMLInputElement>('.colsland-embed-input')!
    let editorMouseDowns = 0
    const countEditorMouseDown = () => {
      editorMouseDowns += 1
    }
    mounted.editor.domElement.addEventListener('mousedown', countEditorMouseDown)
    // ProseMirror must not see this click: its mouseup handler would focus the
    // editor and steal focus from the URL field.
    input.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    expect(editorMouseDowns).toBe(0)
    // Clicks elsewhere in the document still reach the editor normally.
    mounted.host
      .querySelector('.bn-inline-content')!
      .dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    expect(editorMouseDowns).toBe(1)
    mounted.editor.domElement.removeEventListener('mousedown', countEditorMouseDown)
  } finally {
    mounted.close()
  }
})

test('pasting into the URL field is not cancelled by the editor', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed' }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    const input = mounted.host.querySelector<HTMLInputElement>('.colsland-embed-input')!
    let editorPastes = 0
    const countEditorPaste = () => {
      editorPastes += 1
    }
    mounted.editor.domElement.addEventListener('paste', countEditorPaste)

    const textPaste = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(textPaste, 'clipboardData', {
      value: { getData: () => 'https://example.com/page' },
    })
    input.dispatchEvent(textPaste)
    expect(editorPastes).toBe(0)
    expect(textPaste.defaultPrevented).toBe(false)

    // Iframe tags are still extracted by the field before the native paste.
    const iframePaste = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(iframePaste, 'clipboardData', {
      value: {
        getData: (type: string) =>
          type === 'text/html'
            ? '<iframe src="https://example.com/embed"></iframe>'
            : '',
      },
    })
    input.dispatchEvent(iframePaste)
    expect(iframePaste.defaultPrevented).toBe(true)
    await settle(50)
    expect(input.value).toBe('https://example.com/embed')
    mounted.editor.domElement.removeEventListener('paste', countEditorPaste)
  } finally {
    mounted.close()
  }
})

test('committing a URL returns focus to the editor', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed' }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    const input = mounted.host.querySelector<HTMLInputElement>('.colsland-embed-input')!
    input.focus()
    setInputValue(input, 'https://example.com/page')
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }),
    )
    await settle()
    // The field unmounts on commit; focus must not fall back to <body>, or
    // document shortcuts such as undo silently stop working.
    expect(mounted.editor.domElement.contains(document.activeElement)).toBe(true)
  } finally {
    mounted.close()
  }
})

test('the context-menu edit action switches the card to the URL field', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed', props: { url: 'https://example.com/page' } }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    expect(
      mounted.host
        .querySelector('[data-content-type="embed"]')
        ?.getAttribute('data-url'),
    ).toBe('https://example.com/page')
    expect(mounted.host.querySelector('.colsland-embed-input')).toBeNull()

    mounted.host
      .querySelector<HTMLElement>('.colsland-embed-root')!
      .dispatchEvent(new CustomEvent('colsland-embed-edit'))
    await settle(50)
    const input = mounted.host.querySelector<HTMLInputElement>('.colsland-embed-input')
    expect(input).not.toBeNull()
    expect(document.activeElement).toBe(input!)
  } finally {
    mounted.close()
  }
})

test('editing an existing embed focuses the URL field', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [{ type: 'embed', props: { url: 'https://example.com/page' } }] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    mounted.host
      .querySelector<HTMLButtonElement>('button[aria-label="Change link"]')!
      .click()
    await settle(50)
    const input = mounted.host.querySelector<HTMLInputElement>('.colsland-embed-input')!
    expect(document.activeElement).toBe(input)
  } finally {
    mounted.close()
  }
})

test('embed block supports resizing width/height and alignment classes', async () => {
  const mounted = mountEditor()
  try {
    mounted.editor.insertBlocks(
      [
        {
          type: 'embed',
          props: {
            url: 'https://example.com/page',
            previewWidth: 480,
            previewHeight: 320,
            previewAlign: 'right',
          },
        },
      ] as never,
      mounted.editor.document[0],
      'after',
    )
    await settle()
    const root = mounted.host.querySelector<HTMLElement>('.colsland-embed-root')!
    expect(root.style.width).toBe('480px')
    expect(root.classList.contains('colsland-align-right')).toBe(true)

    const widthHandle = mounted.host.querySelector<HTMLElement>('.colsland-embed-resize-x')!
    widthHandle.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 500 }))
    widthHandle.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 420 }))
    widthHandle.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientX: 420 }))
    await settle(50)
    const resizedBlock = mounted.editor.document.find(block => block.type === 'embed')
    expect((resizedBlock?.props as Record<string, unknown>)?.previewWidth).toBe(400)

    mounted.host.querySelector<HTMLButtonElement>('.colsland-embed-button')!.click()
    await settle()
    const frameWrap = mounted.host.querySelector<HTMLElement>('.colsland-embed-frame-wrap')!
    expect(frameWrap.style.height).toBe('320px')
    expect(frameWrap.classList.contains('colsland-embed-frame-sized')).toBe(true)

    const heightHandle = mounted.host.querySelector<HTMLElement>('.colsland-embed-resize-y')!
    heightHandle.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientY: 400 }))
    heightHandle.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientY: 460 }))
    heightHandle.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientY: 460 }))
    await settle(50)
    const heightUpdated = mounted.editor.document.find(block => block.type === 'embed')
    expect((heightUpdated?.props as Record<string, unknown>)?.previewHeight).toBe(380)

    const cornerHandle = mounted.host.querySelector<HTMLElement>('.colsland-embed-resize-corner')!
    cornerHandle.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 400, clientY: 400 }))
    cornerHandle.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: 450, clientY: 440 }))
    cornerHandle.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientX: 450, clientY: 440 }))
    await settle(50)
    const cornerUpdated = mounted.editor.document.find(block => block.type === 'embed')
    expect((cornerUpdated?.props as Record<string, unknown>)?.previewWidth).toBe(450)
    expect((cornerUpdated?.props as Record<string, unknown>)?.previewHeight).toBe(420)
  } finally {
    mounted.close()
  }
})
