import { afterEach, beforeAll, describe, expect, it, mock } from 'bun:test'
import { Window } from 'happy-dom'
import * as React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

const window = new Window({ url: 'http://localhost' })
Object.assign(globalThis, {
  window,
  document: window.document,
  navigator: window.navigator,
  HTMLElement: window.HTMLElement,
  HTMLButtonElement: window.HTMLButtonElement,
  HTMLInputElement: window.HTMLInputElement,
  getComputedStyle: window.getComputedStyle.bind(window),
  requestAnimationFrame: (callback: FrameRequestCallback) => setTimeout(callback, 0),
  cancelAnimationFrame: clearTimeout,
})

const dom = { window }
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const toast = { error: mock(() => {}), success: mock(() => {}) }

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('sonner', () => ({ toast }))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ComponentProps<'button'>) => <button {...props}>{children}</button>,
}))
mock.module('@/components/ui/card', () => ({
  Card: ({ children }: { children: React.ReactNode }) => <section>{children}</section>,
  CardHeader: ({ children }: { children: React.ReactNode }) => <header>{children}</header>,
  CardTitle: ({ children }: { children: React.ReactNode }) => <h1>{children}</h1>,
  CardDescription: ({ children }: { children: React.ReactNode }) => <p>{children}</p>,
  CardContent: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
}))
mock.module('@/components/ui/input-otp', () => ({
  InputOTP: ({ onChange }: { value: string, onChange: (value: string) => void }) => (
    <button onClick={() => onChange('123456')}>enter verification code</button>
  ),
  InputOTPGroup: () => null,
  InputOTPSlot: () => null,
}))
mock.module('@/components/ui/label', () => ({
  Label: ({ children }: { children: React.ReactNode }) => <label>{children}</label>,
}))
mock.module('@/components/totp-qr-code', () => ({
  TOTPQRCode: ({ secret }: { secret: string }) => <div>QR: {secret}</div>,
}))
mock.module('lucide-react', () => ({
  Loader2: () => null,
  ShieldCheck: () => null,
  Download: () => null,
  Copy: () => null,
  Check: () => null,
  Info: () => null,
}))

// Dynamic import is required: mock.module must be registered before the wizard
// module binds its UI imports.
let TOTPSetupWizardForced: typeof import('./totp-setup-wizard-forced').TOTPSetupWizardForced

beforeAll(async () => {
  ;({ TOTPSetupWizardForced } = await import('./totp-setup-wizard-forced'))
})

const roots: Root[] = []

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
  toast.error.mockClear()
  toast.success.mockClear()
  mock.restore()
})

function render(onComplete = () => {}) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(
    <TOTPSetupWizardForced tempToken="temporary-token" onComplete={onComplete} onCancel={() => {}} />
  ))
  return container
}

async function click(button: Element | undefined) {
  await act(async () => {
    button?.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true }))
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function buttonWithText(container: HTMLElement, text: string) {
  return Array.from(container.querySelectorAll('button')).find(button => button.textContent === text)
}

async function reachBackupCodes(container: HTMLElement) {
  await click(buttonWithText(container, 'setupStepNext'))
  await click(buttonWithText(container, 'setupStepNext'))
  await click(buttonWithText(container, 'enter verification code'))
  await click(buttonWithText(container, 'verifyCode'))
}

describe('TOTPSetupWizardForced backup codes and completion', () => {
  it('downloads and copies backup codes, then completes through step five', async () => {
    globalThis.fetch = mock(async (url: string) => {
      if (url.endsWith('/setup')) {
        return new Response(JSON.stringify({
          data: { secret: 'SECRET', qr_code: 'qr', backup_codes: ['alpha', 'beta'] },
        }), { status: 200 })
      }
      return new Response(JSON.stringify({ data: null }), { status: 200 })
    }) as typeof globalThis.fetch

    const createObjectURL = mock(() => 'blob:codes')
    const revokeObjectURL = mock(() => {})
    Object.assign(URL, { createObjectURL, revokeObjectURL })
    const writeText = mock(async () => {})
    Object.defineProperty(globalThis.navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    })

    const onComplete = mock(() => {})
    const container = render(onComplete)
    await click(buttonWithText(container, 'setupStepNext'))
    expect(container.textContent).toContain('QR: SECRET')

    await click(buttonWithText(container, 'setupStepBack'))
    expect(container.textContent).toContain('setupStep1Title')
    await reachBackupCodes(container)

    expect(container.textContent).toContain('setupStep4Title')
    expect(container.textContent).toContain('alpha')
    expect(container.textContent).toContain('beta')

    await click(buttonWithText(container, 'setupStep4Download'))
    expect(createObjectURL).toHaveBeenCalled()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:codes')

    await click(buttonWithText(container, 'setupStep4Copy'))
    expect(writeText).toHaveBeenCalledWith('alpha\nbeta')
    expect(toast.success).toHaveBeenCalledWith('setupStep4CodesCopied')

    await click(buttonWithText(container, 'setupStepNext'))
    expect(container.textContent).toContain('setupStep5Title')
    await click(buttonWithText(container, 'done'))
    expect(onComplete).toHaveBeenCalledTimes(1)
  })

  it('rejects a short verification code and reports a failed enable', async () => {
    globalThis.fetch = mock(async (url: string) => {
      if (url.endsWith('/setup')) {
        return new Response(JSON.stringify({
          data: { secret: 'SECRET', qr_code: 'qr', backup_codes: ['alpha'] },
        }), { status: 200 })
      }
      return new Response(JSON.stringify({ msg: 'invalid code' }), { status: 400 })
    }) as typeof globalThis.fetch

    const container = render()
    await click(buttonWithText(container, 'setupStepNext'))
    await click(buttonWithText(container, 'setupStepNext'))

    const verify = buttonWithText(container, 'verifyCode')
    expect(verify?.hasAttribute('disabled')).toBe(true)
    await click(verify)
    expect(toast.error).not.toHaveBeenCalled()

    await click(buttonWithText(container, 'enter verification code'))
    await click(buttonWithText(container, 'verifyCode'))
    expect(toast.error).toHaveBeenCalledWith('twoFactorInvalid')
    expect(container.textContent).toContain('setupStep3Title')
  })

  it('lets the user back out from step three', async () => {
    globalThis.fetch = mock(async () => new Response(JSON.stringify({
      data: { secret: 'SECRET', qr_code: 'qr', backup_codes: ['alpha'] },
    }), { status: 200 })) as typeof globalThis.fetch

    const container = render()
    await click(buttonWithText(container, 'setupStepNext'))
    await click(buttonWithText(container, 'setupStepNext'))
    await click(buttonWithText(container, 'setupStepBack'))
    expect(container.textContent).toContain('setupStep2Title')
    expect(container.textContent).toContain('QR: SECRET')
  })
})
