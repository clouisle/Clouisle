import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { BlockNoteEditor } from '@blocknote/core'

import { documentSchema } from '@/lib/collab/document-schema'
import {
  extractIframeSource,
  insertPastedEmbed,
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
