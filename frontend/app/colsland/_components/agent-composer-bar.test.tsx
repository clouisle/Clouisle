import { afterAll, afterEach, beforeAll, expect, mock, test } from 'bun:test'
import { GlobalRegistrator } from '@happy-dom/global-registrator'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { AgentComposerBar } from './agent-composer-bar'

beforeAll(() => {
  if (!GlobalRegistrator.isRegistered) GlobalRegistrator.register({ url: 'http://localhost' })
})
afterAll(async () => {
  if (GlobalRegistrator.isRegistered) await GlobalRegistrator.unregister()
})

const roots: Root[] = []
afterEach(async () => {
  for (const root of roots.splice(0)) await act(async () => root.unmount())
  document.body.innerHTML = ''
})

test('AgentComposerBar handles single-agent avatar fallback, continue status text, and send action', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  const onSend = mock(() => {})

  await act(async () => {
    root.render(
      <AgentComposerBar
        targets={[{ agentId: 'agent-1', name: 'Writer', icon: '/avatar.png' }]}
        targetsLabel="Writer"
        modeText="Continues “Draft outline”"
        isContinue
        canSend
        submitting={false}
        position={{ top: 10, left: 8, width: 400 }}
        sendLabel="Send"
        onSend={onSend}
      />,
    )
  })

  const bar = host.querySelector<HTMLElement>('[data-agent-composer-bar]')!
  expect(bar.style.top).toBe('10px')
  expect(bar.dataset.agentComposerCount).toBe('1')
  expect(bar.dataset.agentComposerMode).toBe('continue')
  expect(host.querySelector('.colsland-agent-composer-dot')).not.toBeNull()
  expect(host.querySelector('[data-agent-composer-mode-text]')?.textContent).toBe('Continues “Draft outline”')
  expect(host.querySelector('[data-agent-composer-mode-trigger]')).toBeNull()

  const img = host.querySelector<HTMLImageElement>('img')!
  expect(img.getAttribute('src')).toBe('/avatar.png')
  await act(async () => {
    img.dispatchEvent(new Event('error'))
  })
  expect(host.querySelector('.colsland-agent-composer-avatar')?.textContent).toBe('W')

  // Clicking bar swallows mouse/click propagation
  bar.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
  bar.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))

  const sendBtn = host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')!
  sendBtn.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
  await act(async () => {
    sendBtn.click()
  })
  expect(onSend).toHaveBeenCalledTimes(1)
})

test('AgentComposerBar renders stacked avatars with overflow badge for 4+ agents and omits single-agent dot', async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)

  await act(async () => {
    root.render(
      <AgentComposerBar
        targets={[
          { agentId: 'a1', name: 'Alpha', icon: '🤖' },
          { agentId: 'a2', name: 'Beta' },
          { agentId: 'a3', name: 'Gamma' },
          { agentId: 'a4', name: 'Delta' },
        ]}
        targetsLabel="Alpha, Beta (4 agents)"
        modeText="Starts on send"
        isContinue={false}
        canSend={false}
        submitting={false}
        position={null}
        sendLabel="Send"
        onSend={() => {}}
      />,
    )
  })

  const bar = host.querySelector<HTMLElement>('[data-agent-composer-bar]')!
  expect(bar.dataset.agentComposerCount).toBe('4')
  expect(bar.dataset.agentComposerMode).toBe('new')
  expect(bar.style.top).toBe('0px')
  expect(host.querySelector('.colsland-agent-composer-dot')).toBeNull()
  const avatars = host.querySelectorAll<HTMLElement>('.colsland-agent-composer-avatar')
  expect(avatars.length).toBe(4) // 3 visible + 1 overflow
  expect(avatars[0]!.textContent).toBe('🤖')
  expect(avatars[1]!.textContent).toBe('B')
  expect(avatars[1]!.classList.contains('is-stacked')).toBe(true)
  expect(avatars[3]!.textContent).toBe('+1')
  expect(avatars[3]!.classList.contains('is-overflow')).toBe(true)
  expect(host.querySelector('.colsland-agent-composer-name')?.textContent).toBe('Alpha, Beta (4 agents)')
  expect(host.querySelector<HTMLButtonElement>('[data-agent-composer-send]')?.disabled).toBe(true)
})
