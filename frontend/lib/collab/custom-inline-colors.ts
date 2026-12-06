'use client'

/**
 * Arbitrary inline text/background colors for BlockNote styles.
 *
 * BlockNote stores any string in a style mark (`textColor: "#ff0000"`) and
 * renders it as `data-style-type`/`data-value` spans, but only ships CSS for
 * its named palette. Hex values therefore need a generated CSS rule per color,
 * plus a color input inside the built-in color-picker popover.
 */

const HEX = /^#[0-9a-f]{6}$/i
const registered = new Set<string>()
let styleElement: HTMLStyleElement | null = null

function styleTag(documentRef: Document): HTMLStyleElement {
  if (styleElement?.isConnected) return styleElement
  const style = documentRef.createElement('style')
  style.setAttribute('data-colsland-inline-colors', '')
  documentRef.head.append(style)
  styleElement = style
  return style
}

/** Make a hex value render for text and background style marks. */
export function registerInlineColor(value: string): void {
  if (!HEX.test(value) || registered.has(value)) return
  registered.add(value)
  const documentRef = globalThis.document
  if (!documentRef) return
  // Inline marks use data-style-type/data-value; block-level colors use
  // data-text-color/data-background-color on the block content.
  styleTag(documentRef).textContent +=
    `[data-style-type="textColor"][data-value="${value}"],`
    + `.bn-block:has(> .bn-block-content[data-text-color="${value}"]){color:${value}}`
    + `[data-style-type="backgroundColor"][data-value="${value}"],`
    + `.bn-block:has(> .bn-block-content[data-background-color="${value}"]){background-color:${value}}`
}

/** Register colors already present in a rendered document and keep watching. */
export function installInlineColorStyles(root: HTMLElement): () => void {
  const scan = () => {
    const register = (selector: string, reader: (element: HTMLElement) => string) => {
      root.querySelectorAll<HTMLElement>(selector).forEach(element => {
        registerInlineColor(reader(element))
      })
    }
    register('[data-value^="#"]', element => element.dataset.value ?? '')
    register('[data-text-color^="#"]', element => element.dataset.textColor ?? '')
    register(
      '[data-background-color^="#"]',
      element => element.dataset.backgroundColor ?? '',
    )
  }
  scan()
  const observer = new MutationObserver(scan)
  observer.observe(root, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ['data-value', 'data-text-color', 'data-background-color'],
  })
  return () => observer.disconnect()
}

export type InlineColorKind = 'text' | 'background'

export interface CustomColorPickerLabels {
  custom: string
  shortCustom: string
  text: string
  background: string
}

/**
 * Inject a compact custom-color row into BlockNote's color-picker popover.
 * The popover is rendered imperatively, so its DOM is decorated on appearance.
 */
export function installCustomColorPicker(
  onPick: (kind: InlineColorKind, hex: string) => void,
  labels: CustomColorPickerLabels,
  getActiveColor?: (kind: InlineColorKind) => string | undefined,
): () => void {
  const lastCustomColor: Record<InlineColorKind, string> = {
    text: '#111827',
    background: '#ffffff',
  }
  const decorate = () => {
    for (const dropdown of document.querySelectorAll<HTMLElement>(
      '.bn-color-picker-dropdown',
    )) {
      if (dropdown.querySelector('.colsland-custom-colors')) continue

      const row = document.createElement('div')
      row.className = 'colsland-custom-colors'
      for (const kind of ['text', 'background'] as const) {
        const label = document.createElement('label')
        label.className = 'colsland-custom-color'
        const swatch = document.createElement('span')
        swatch.className = 'bn-color-icon colsland-custom-color-icon'
        swatch.textContent = 'A'
        swatch.setAttribute('aria-hidden', 'true')
        const title = document.createElement('span')
        title.className = 'colsland-custom-color-title'
        title.textContent = labels.shortCustom
        const check = document.createElement('span')
        check.className = 'colsland-custom-color-check'
        check.textContent = '✓'
        check.setAttribute('aria-hidden', 'true')
        const input = document.createElement('input')
        input.type = 'color'
        input.setAttribute('aria-label', `${kind === 'text' ? labels.text : labels.background} ${labels.custom}`)
        const active = getActiveColor?.(kind)
        input.value = HEX.test(active ?? '') ? active! : lastCustomColor[kind]
        const updateSwatch = () => {
          if (kind === 'text') {
            swatch.style.color = input.value
          } else {
            swatch.style.backgroundColor = input.value
            const red = parseInt(input.value.slice(1, 3), 16)
            const green = parseInt(input.value.slice(3, 5), 16)
            const blue = parseInt(input.value.slice(5, 7), 16)
            swatch.style.color = (red * 299 + green * 587 + blue * 114) / 1000 >= 128
              ? '#111111'
              : '#ffffff'
          }
        }
        updateSwatch()
        if (active?.toLowerCase() === input.value) label.dataset.selected = 'true'
        input.addEventListener('input', () => {
          lastCustomColor[kind] = input.value
          updateSwatch()
          registerInlineColor(input.value)
          onPick(kind, input.value)
          label.dataset.selected = 'true'
        })
        label.append(swatch, title, check, input)
        row.append(label)
      }
      dropdown.append(row)
    }
  }
  decorate()
  const observer = new MutationObserver(decorate)
  observer.observe(document.body, { childList: true, subtree: true })
  return () => observer.disconnect()
}
