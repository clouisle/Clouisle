import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'

import {
  installCustomColorPicker,
  installInlineColorStyles,
} from './custom-inline-colors'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) {
    GlobalRegistrator.register({ url: 'http://localhost' })
  }
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

function tick(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 0))
}

test('registers block-level hex colors for existing content', () => {
  const root = document.createElement('div')
  root.innerHTML =
    '<div class="bn-block"><div class="bn-block-content" data-text-color="#0a0b0c" data-background-color="#0d0e0f">x</div></div>'
  const stop = installInlineColorStyles(root)
  const style = document.querySelector('style[data-colsland-inline-colors]')
  expect(style?.textContent).toContain(
    '.bn-block:has(> .bn-block-content[data-text-color="#0a0b0c"])',
  )
  expect(style?.textContent).toContain(
    '.bn-block:has(> .bn-block-content[data-background-color="#0d0e0f"])',
  )
  stop()
})

test('renders hex style marks by registering a css rule', () => {
  const root = document.createElement('div')
  root.innerHTML =
    '<span data-style-type="textColor" data-value="#ff0000">x</span>'
  const stop = installInlineColorStyles(root)
  const style = document.querySelector('style[data-colsland-inline-colors]')
  expect(style?.textContent).toContain(
    '[data-style-type="textColor"][data-value="#ff0000"]',
  )
  expect(style?.textContent).toContain('color:#ff0000')
  stop()
})

test('injects one custom color row into the color picker and reports picks', async () => {
  const dropdown = document.createElement('div')
  dropdown.className = 'bn-color-picker-dropdown'
  document.body.append(dropdown)
  const picks: Array<[string, string]> = []
  const stop = installCustomColorPicker(
    (kind, hex) => picks.push([kind, hex]),
    { custom: '自定义颜色', shortCustom: '自定义', text: '文字', background: '背景' },
  )
  try {
    expect(dropdown.querySelectorAll('input[type="color"]')).toHaveLength(2)
    // A mutation inside the popover must not append a second row.
    dropdown.append(document.createElement('span'))
    await tick()
    expect(dropdown.querySelectorAll('.colsland-custom-colors')).toHaveLength(1)

    const inputs = dropdown.querySelectorAll<HTMLInputElement>('input[type="color"]')
    expect(inputs[0].getAttribute('aria-label')).toBe('文字 自定义颜色')
    expect(inputs[1].getAttribute('aria-label')).toBe('背景 自定义颜色')
    inputs[0].value = '#123456'
    inputs[0].dispatchEvent(new Event('input', { bubbles: true }))
    inputs[1].value = '#abcdef'
    inputs[1].dispatchEvent(new Event('input', { bubbles: true }))
    expect(picks).toEqual([['text', '#123456'], ['background', '#abcdef']])
  } finally {
    stop()
    dropdown.remove()
  }
})

test('shows the active custom color and its selected state', () => {
  const dropdown = document.createElement('div')
  dropdown.className = 'bn-color-picker-dropdown'
  document.body.append(dropdown)
  const stop = installCustomColorPicker(
    () => undefined,
    { custom: '自定义颜色', shortCustom: '自定义', text: '文字', background: '背景' },
    kind => (kind === 'text' ? '#123ABC' : 'red'),
  )
  try {
    const entries = dropdown.querySelectorAll<HTMLElement>(
      '.colsland-custom-color',
    )
    expect(entries).toHaveLength(2)
    const [text, background] = entries
    expect(text.querySelector('input')!.value).toBe('#123abc')
    expect(text.querySelector<HTMLElement>('.bn-color-icon')!.style.color).toBe('#123abc')
    expect(text.dataset.selected).toBe('true')
    // A named preset color is active, so the custom entry must not claim it.
    expect(background.dataset.selected).toBeUndefined()
  } finally {
    stop()
    dropdown.remove()
  }
})
