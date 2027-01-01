import { describe, expect, test } from 'bun:test'
import { matchRoutes, type RouteObject } from 'react-router-dom'

import { routes } from './routes'

const LEGACY_ROUTE_PATTERNS = [
  '/',
  '/login',
  '/register',
  '/forgot-password',
  '/reset-password',
  '/change-password',
  '/totp-setup',
  '/verify',
  '/sso-callback',
  '/sso-link-callback',
  '/app',
  '/app/capabilities',
  '/app/capabilities/code',
  '/app/capabilities/skills/:id',
  '/app/models',
  '/app/apps',
  '/app/apps/:id',
  '/app/apps/:id/logs',
  '/app/apps/:id/monitor',
  '/app/apps/:id/api',
  '/app/apps/workflow/:id',
  '/app/apps/workflow/:id/logs',
  '/app/apps/workflow/:id/monitor',
  '/app/apps/workflow/:id/api',
  '/app/team',
  '/app/kb',
  '/app/kb/:id',
  '/app/kb/:id/search',
  '/app/kb/:id/api',
  '/app/kb/:id/documents/preview',
  '/app/kb/:id/documents/:docId',
  '/app/api-keys',
  '/app/memories',
  '/app/messages',
  '/dashboard',
  '/dashboard/observability',
  '/dashboard/observability/runs/:source/:runId',
  '/activities',
  '/api-keys',
  '/apps',
  '/apps/agents/:id/edit',
  '/apps/workflows/:id/edit',
  '/audit-logs',
  '/capabilities',
  '/capabilities/code',
  '/capabilities/skills/:id',
  '/deliveries',
  '/knowledge-bases',
  '/knowledge-bases/:id',
  '/knowledge-bases/:id/search',
  '/knowledge-bases/:id/api',
  '/knowledge-bases/:id/documents/preview',
  '/knowledge-bases/:id/documents/:docId',
  '/memories',
  '/models',
  '/notifications',
  '/permissions',
  '/roles',
  '/teams',
  '/users',
  '/site-settings',
  '/site-settings/security',
  '/site-settings/storage',
  '/site-settings/parsing',
  '/site-settings/integrations',
  '/site-settings/integrations/email',
  '/site-settings/integrations/webhook',
  '/site-settings/integrations/wechat',
  '/site-settings/integrations/feishu',
  '/site-settings/watermark',
  '/site-settings/notifications',
  '/site-settings/memory',
  '/site-settings/bot',
  '/chat/:id',
  '/run/:id',
  '/embed/agent/:id',
  '/embed/workflow/:id',
  '/colsland',
  '/colsland/bot',
  '/colsland/todo',
  '/colsland/projects/:projectId',
  '/colsland/projects/:projectId/documents/:documentId',
  '/colsland/projects/:projectId/files/:assetId',
  '/colsland/projects/:projectId/folders/:folderId',
  '*',
] as const

function collectPatterns(route: RouteObject, base = ''): string[] {
  const path = route.path ?? ''
  if (!path) {
    return (route.children ?? []).flatMap((child) => collectPatterns(child, base))
  }
  const full = path === '*'
    ? '*'
    : path.startsWith('/')
      ? path
      : `/${[base.replace(/^\//, ''), path].filter(Boolean).join('/')}`

  return [
    ...(full ? [full] : []),
    ...(route.children ?? []).flatMap((child) => collectPatterns(child, full)),
  ]
}

function matchedPattern(url: string): string | undefined {
  const matches = matchRoutes(routes, url)
  return matches?.[matches.length - 1]?.route.path
}

describe('route contract', () => {
  test('contains every legacy page path and no extras', () => {
    const actual = routes.flatMap((route) => collectPatterns(route))
    expect(new Set(actual)).toEqual(new Set(LEGACY_ROUTE_PATTERNS))
    expect(actual.filter((path) => path !== '*')).toHaveLength(LEGACY_ROUTE_PATTERNS.length - 1)
  })

  test('matches unknown dynamic IDs for nested resources and runs', () => {
    expect(matchedPattern('/app/apps/unknown-agent')).toBe('app/apps/:id')
    expect(matchedPattern('/app/apps/unknown-agent/monitor')).toBe('app/apps/:id/monitor')
    expect(matchedPattern('/app/kb/unknown-kb/documents/unknown-doc')).toBe('app/kb/:id/documents/:docId')
    expect(matchedPattern('/knowledge-bases/unknown-kb/documents/preview?docs=a,b')).toBe('knowledge-bases/:id/documents/preview')
    expect(matchedPattern('/dashboard/observability/runs/unknown-source/unknown-run')).toBe('dashboard/observability/runs/:source/:runId')
    expect(matchedPattern('/run/unknown-run?type=workflow')).toBe('run/:id')
    expect(matchedPattern('/chat/unknown-agent')).toBe('chat/:id')
    expect(matchedPattern('/embed/agent/unknown-agent?token=x')).toBe('embed/agent/:id')
    expect(matchedPattern('/colsland/bot')).toBe('colsland/bot')
    expect(matchedPattern('/colsland/projects/project-1')).toBe('colsland/projects/:projectId')
    expect(matchedPattern('/colsland/projects/project-1/documents/doc-1')).toBe(
      'colsland/projects/:projectId/documents/:documentId',
    )
  })

  test('keeps Next.js case-sensitive path matching', () => {
    expect(matchedPattern('/App')).toBe('*')
    expect(matchedPattern('/APP/APPS')).toBe('*')
    expect(matchedPattern('/app/Capabilities')).toBe('*')
  })

  test('falls through unknown routes to the not-found route', () => {
    expect(matchedPattern('/no-such-page')).toBe('*')
    expect(matchedPattern('/app/apps/unknown/deeper')).toBe('*')
  })
})
