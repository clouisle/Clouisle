import { afterAll, beforeAll, expect, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import { mergeHistoryAttributionRuns } from './rich-editor'

beforeAll(() => { if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' }) })
afterAll(async () => { if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister() })

function mark(userIds: string | null, text = 'changed'): HTMLElement {
  const block = document.createElement('div')
  block.dataset.nodeType = 'blockContainer'
  const inset = document.createElement('ins')
  if (userIds !== null) inset.dataset.userIds = userIds
  const target = document.createElement('span')
  target.className = 'bn-suggestion-mark'
  target.textContent = text
  inset.append(target)
  block.append(inset)
  return block
}

test('keeps the neutral colour when author metadata is missing or malformed', () => {
  const malformed = mark('{not json')
  const empty = mark('[]')
  const invalidShape = mark('{"user":1}')
  const root = document.createElement('div')
  root.append(malformed, empty, invalidShape)

  mergeHistoryAttributionRuns(root)

  for (const block of [malformed, empty, invalidShape]) {
    const target = block.querySelector<HTMLElement>('.bn-suggestion-mark')!
    expect(target.style.getPropertyValue('--colsland-diff-color')).toBe('')
  }
})

test('colours a run with the first author and merges duplicate chips', () => {
  const author = '11111111-1111-4111-8111-111111111111'
  const root = document.createElement('div')
  const block = document.createElement('div')
  block.dataset.nodeType = 'blockContainer'
  for (const text of ['abc', 'def']) {
    const inset = document.createElement('ins')
    inset.dataset.userIds = JSON.stringify([author])
    const target = document.createElement('span')
    target.className = 'bn-suggestion-mark'
    target.textContent = text
    inset.append(target)
    block.append(inset)
  }
  root.append(block)

  mergeHistoryAttributionRuns(root)

  const marks = root.querySelectorAll<HTMLElement>('ins[data-user-ids]')
  expect(marks[0].dataset.colslandDiffMerged).toBeUndefined()
  expect(marks[1].dataset.colslandDiffMerged).toBe('true')
  expect(
    root.querySelector<HTMLElement>('.bn-suggestion-mark')!.style.getPropertyValue('--colsland-diff-color'),
  ).toStartWith('#')
})
