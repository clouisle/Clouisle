import { afterEach, expect, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import {
  EmailIcon,
  FeishuIcon,
  IntegrationIcon,
  OAuthIcon,
  OpenIdIcon,
  WeChatIcon,
  WebhookIcon,
} from './integration-icon'

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const renderers: ReactTestRenderer[] = []

function renderElement(element: React.ReactElement) {
  let renderer: ReactTestRenderer
  act(() => {
    renderer = create(element)
  })
  renderers.push(renderer!)
  return renderer!
}

afterEach(() => {
  act(() => renderers.splice(0).forEach((renderer) => renderer.unmount()))
})

test('renders custom iconUrl as img when provided', () => {
  const renderer = renderElement(
    <IntegrationIcon
      providerType="oidc"
      iconUrl="https://idp.example.com/logo.svg"
      size={32}
      className="custom-logo"
    />,
  )
  const img = renderer.root.findByType('img')
  expect(img.props.src).toBe('https://idp.example.com/logo.svg')
  expect(img.props.alt).toBe('')
  expect(img.props.width).toBe(32)
  expect(img.props.height).toBe(32)
  expect(img.props.className).toContain('custom-logo')
  expect(renderer.root.findAllByType('svg')).toHaveLength(0)
})

test('renders official inline SVG brand logos for builtin and standard SSO providers', () => {
  const cases = [
    { providerType: 'feishu', expectedColors: ['#00D6B9', '#3370FF', '#133C9A'] },
    { providerType: 'wechat', expectedColors: ['#07C160'] },
    { providerType: 'webhook', expectedColors: ['#C73A63'] },
    { providerType: 'oidc', expectedColors: ['#F78C40'] },
    { providerType: 'oauth2', expectedColors: [] },
    { providerType: 'email', expectedColors: ['#367AF2'] },
    { providerType: 'saml2', expectedColors: [] },
    { providerType: 'cas', expectedColors: [] },
  ] as const

  for (const { providerType, expectedColors } of cases) {
    const renderer = renderElement(<IntegrationIcon providerType={providerType} size={24} />)
    const svg = renderer.root.find((node) => node.type === 'svg' && node.props['data-icon'] === providerType)
    expect(svg.props['aria-hidden']).toBe('true')
    const fills = svg.findAllByType('path').map((path) => path.props.fill)
    for (const color of expectedColors) {
      expect(fills).toContain(color)
    }
  }
})

test('brand SVG components accept custom size and className props', () => {
  const components = [FeishuIcon, WeChatIcon, WebhookIcon, OpenIdIcon, OAuthIcon, EmailIcon]
  for (const IconComponent of components) {
    const renderer = renderElement(<IconComponent size={20} className="brand-mark" />)
    const svg = renderer.root.findByType('svg')
    expect(svg.props.width).toBe(20)
    expect(svg.props.height).toBe(20)
    expect(svg.props.className).toContain('brand-mark')
  }
})
