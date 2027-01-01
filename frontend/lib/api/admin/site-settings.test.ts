import { describe, expect, it, spyOn } from 'bun:test'

import { api } from '../client'
import { siteSettingsApi } from './site-settings'

const response = (settings: Record<string, unknown>) => ({ settings })

describe('siteSettingsApi requests', () => {
  it('builds optional category queries and unwraps settings', async () => {
    const get = spyOn(api, 'get')
      .mockResolvedValueOnce(response({ one: 1 }))
      .mockResolvedValueOnce(response({ two: 2 }))
      .mockResolvedValueOnce({ key: 'site_name', value: 'Clouisle' })

    try {
      expect(await siteSettingsApi.getAll()).toEqual({ one: 1 })
      expect(await siteSettingsApi.getAll('security')).toEqual({ two: 2 })
      expect(await siteSettingsApi.get('site_name')).toEqual({ key: 'site_name', value: 'Clouisle' })
      expect(get).toHaveBeenNthCalledWith(1, '/admin/site-settings')
      expect(get).toHaveBeenNthCalledWith(2, '/admin/site-settings?category=security')
      expect(get).toHaveBeenNthCalledWith(3, '/admin/site-settings/site_name')
    } finally {
      get.mockRestore()
    }
  })

  it('sends exact update and reset payloads and returns unwrapped values', async () => {
    const put = spyOn(api, 'put')
      .mockResolvedValueOnce({ key: 'site_name', value: 'New name' })
      .mockResolvedValueOnce(response({ site_name: 'New name' }))
      .mockResolvedValueOnce(response({ allow_registration: false }))
    const post = spyOn(api, 'post')
      .mockResolvedValueOnce(response({ all: 'reset' }))
      .mockResolvedValueOnce(response({ email: 'reset' }))

    try {
      expect(await siteSettingsApi.update('site_name', 'New name')).toEqual({ key: 'site_name', value: 'New name' })
      expect(await siteSettingsApi.bulkUpdate({ site_name: 'New name' })).toEqual({ site_name: 'New name' })
      expect(await siteSettingsApi.updateSecurity({ allow_registration: false })).toEqual({ allow_registration: false })
      expect(await siteSettingsApi.reset()).toEqual({ all: 'reset' })
      expect(await siteSettingsApi.reset('email')).toEqual({ email: 'reset' })

      expect(put).toHaveBeenNthCalledWith(1, '/admin/site-settings/site_name', { value: 'New name' })
      expect(put).toHaveBeenNthCalledWith(2, '/admin/site-settings', { settings: { site_name: 'New name' } }, undefined)
      expect(put).toHaveBeenNthCalledWith(3, '/admin/site-settings', { settings: { allow_registration: false } }, { silent: true })
      expect(post).toHaveBeenNthCalledWith(1, '/admin/site-settings/reset', null)
      expect(post).toHaveBeenNthCalledWith(2, '/admin/site-settings/reset?category=email', null)
    } finally {
      put.mockRestore()
      post.mockRestore()
    }
  })

  it('normalizes general settings defaults and accepted optional values', async () => {
    const get = spyOn(api, 'get')
      .mockResolvedValueOnce(response({}))
      .mockResolvedValueOnce(response({
        site_name: '',
        auth_page_layout: 'split',
        theme_mode: 'dark',
        theme_branding_display: 'icon_only',
        theme_primary_color: '  #AbC  ',
        theme_background_color: 'not-a-color',
        terms_enabled: true,
      }))

    try {
      const defaults = await siteSettingsApi.getGeneral()
      expect(defaults.site_name).toBe('Clouisle')
      expect(defaults.auth_page_layout).toBe('centered')
      expect(defaults.theme_mode).toBe('system')
      expect(defaults.theme_branding_display).toBe('full')
      expect(defaults.theme_primary_color).toBe('')
      expect(defaults.terms_enabled).toBe(false)

      const configured = await siteSettingsApi.getGeneral()
      expect(configured.site_name).toBe('')
      expect(configured.auth_page_layout).toBe('split')
      expect(configured.theme_mode).toBe('dark')
      expect(configured.theme_branding_display).toBe('icon_only')
      expect(configured.theme_primary_color).toBe('#AbC')
      expect(configured.theme_background_color).toBe('')
      expect(configured.terms_enabled).toBe(true)
      expect(get).toHaveBeenNthCalledWith(1, '/admin/site-settings?category=general')
      expect(get).toHaveBeenNthCalledWith(2, '/admin/site-settings?category=general')
    } finally {
      get.mockRestore()
    }
  })

  it('loads security branches and category defaults from exact routes', async () => {
    const get = spyOn(api, 'get').mockResolvedValue(response({
      model_endpoint_allowlist: [],
      ssrf_allowed_targets: ['10.0.0.0/16'],
      sandbox_network_allowlist: ['pypi.org'],
    }))
    try {
      const security = await siteSettingsApi.getSecurity()
      expect(security).toMatchObject({
        allow_registration: true,
        require_approval: false,
        min_password_length: 8,
        password_expiration_days: 90,
        require_totp: false,
      })
      expect(security).toHaveProperty('model_endpoint_allowlist', [])
      expect(security).toHaveProperty('ssrf_allowed_targets', ['10.0.0.0/16'])
      expect(security).toHaveProperty('sandbox_network_allowlist', ['pypi.org'])
      expect(security).toHaveProperty('model_endpoint_allowlist_enabled', true)
      expect(security).toHaveProperty('ssrf_protection_enabled', true)
      expect(security).toHaveProperty('sandbox_network_allowlist_enabled', true)
      expect(get.mock.calls.map(([route]) => route)).toEqual([
        '/admin/site-settings?category=security',
      ])
    } finally {
      get.mockRestore()
    }
  })

  it('treats only an explicit boolean false as a disabled restriction', async () => {
    const get = spyOn(api, 'get').mockResolvedValue(response({
      model_endpoint_allowlist: [],
      sandbox_network_allowlist: [],
      model_endpoint_allowlist_enabled: false,
      ssrf_protection_enabled: 'false',
      sandbox_network_allowlist_enabled: 0,
    }))

    try {
      const security = await siteSettingsApi.getSecurity()
      expect(security.model_endpoint_allowlist_enabled).toBe(false)
      expect(security.ssrf_protection_enabled).toBe(true)
      expect(security.sandbox_network_allowlist_enabled).toBe(true)
    } finally {
      get.mockRestore()
    }
  })

  it('rejects missing or malformed model endpoint allowlists', async () => {
    for (const value of [undefined, 'invalid', ['https://api.example.com', 42]]) {
      const securitySettings = value === undefined
        ? {}
        : { model_endpoint_allowlist: value }
      const get = spyOn(api, 'get')
        .mockResolvedValueOnce(response(securitySettings))
        .mockResolvedValueOnce(response({}))

      try {
        await expect(siteSettingsApi.getSecurity()).rejects.toThrow(
          'Invalid model endpoint allowlist response'
        )
      } finally {
        get.mockRestore()
      }
    }
  })

  it('rejects missing or malformed sandbox egress allowlists', async () => {
    for (const value of [undefined, 'invalid', ['pypi.org', 42]]) {
      const securitySettings = value === undefined
        ? { model_endpoint_allowlist: [] }
        : { model_endpoint_allowlist: [], sandbox_network_allowlist: value }
      const get = spyOn(api, 'get')
        .mockResolvedValueOnce(response(securitySettings))
        .mockResolvedValueOnce(response({}))

      try {
        await expect(siteSettingsApi.getSecurity()).rejects.toThrow(
          'Invalid sandbox network allowlist response'
        )
      } finally {
        get.mockRestore()
      }
    }
  })

  it('uses exact action, archive, and auto-notification requests', async () => {
    const post = spyOn(api, 'post')
      .mockResolvedValueOnce({ task_id: 'task-1', status: 'queued' })
    const get = spyOn(api, 'get')
      .mockResolvedValueOnce({ task_id: 'task-1', status: 'done' })
      .mockResolvedValueOnce({ enabled: true, events: [] })
    const put = spyOn(api, 'put').mockResolvedValue({ enabled: false, events: [] })

    try {
      expect(await siteSettingsApi.archiveAuditLogs()).toEqual({ task_id: 'task-1', status: 'queued' })
      expect(await siteSettingsApi.getArchiveTaskStatus('task-1')).toEqual({ task_id: 'task-1', status: 'done' })
      expect(await siteSettingsApi.getAutoNotifications()).toEqual({ enabled: true, events: [] })
      expect(await siteSettingsApi.updateAutoNotifications({ enabled: false, events: [] })).toEqual({ enabled: false, events: [] })

      expect(post.mock.calls).toEqual([
        ['/admin/site-settings/archive-audit-logs', null, { silent: true }],
      ])
      expect(get).toHaveBeenNthCalledWith(1, '/admin/site-settings/archive-audit-logs/task-1')
      expect(get).toHaveBeenNthCalledWith(2, '/admin/site-settings/auto-notifications')
      expect(put).toHaveBeenCalledWith('/admin/site-settings/auto-notifications', { enabled: false, events: [] })
    } finally {
      post.mockRestore()
      get.mockRestore()
      put.mockRestore()
    }
  })

  it('delegates category updates through the bulk update payload', async () => {
    const put = spyOn(api, 'put').mockResolvedValue(response({ saved: true }))
    const updates = [
      () => siteSettingsApi.updateGeneral({ site_name: 'New' }),
      () => siteSettingsApi.updateWatermark({ watermark_enabled: true }),
    ]

    try {
      for (const update of updates) expect(await update()).toEqual({ saved: true })
      expect(put.mock.calls).toEqual([
        ['/admin/site-settings', { settings: { site_name: 'New' } }, undefined],
        ['/admin/site-settings', { settings: { watermark_enabled: true } }, { silent: true }],
      ])
    } finally {
      put.mockRestore()
    }
  })

  it('normalizes and clamps watermark settings', async () => {
    const get = spyOn(api, 'get')
      .mockResolvedValueOnce(response({
        watermark_enabled: true,
        watermark_content: '   ',
        watermark_opacity: 999,
        watermark_font_size: 4.5,
        watermark_rotation: -120,
        watermark_gap: 12,
        watermark_color: 'blue',
      }))
      .mockResolvedValueOnce(response({
        watermark_enabled: 'yes',
        watermark_content: '{email}',
        watermark_opacity: 20,
        watermark_font_size: 16,
        watermark_rotation: -30,
        watermark_gap: 180,
        watermark_color: '#abc',
      }))

    try {
      expect(await siteSettingsApi.getWatermark()).toEqual({
        watermark_enabled: true,
        watermark_content: '{username} {date} {time}',
        watermark_opacity: 100,
        watermark_font_size: 16,
        watermark_rotation: -120,
        watermark_gap: 12,
        watermark_color: '',
      })
      expect(await siteSettingsApi.getWatermark()).toEqual({
        watermark_enabled: false,
        watermark_content: '{email}',
        watermark_opacity: 20,
        watermark_font_size: 16,
        watermark_rotation: -30,
        watermark_gap: 180,
        watermark_color: '#abc',
      })
      expect(get.mock.calls).toEqual([
        ['/admin/site-settings?category=watermark'],
        ['/admin/site-settings?category=watermark'],
      ])
    } finally {
      get.mockRestore()
    }
  })

  it('loads bot settings defaults and updates through the bot category', async () => {
    const get = spyOn(api, 'get')
      .mockResolvedValueOnce(response({}))
      .mockResolvedValueOnce(response({
        bot_triggers_enabled: false,
        bot_trigger_min_interval_seconds: 1200,
        bot_trigger_script_max_code_chars: 20000,
      }))
    const put = spyOn(api, 'put').mockResolvedValue(response({ saved: true }))

    try {
      expect(await siteSettingsApi.getBot()).toMatchObject({
        bot_triggers_enabled: true,
        bot_trigger_max_active_per_user: 10,
        bot_trigger_min_interval_seconds: 900,
        bot_trigger_script_allow_network: false,
        bot_trigger_script_max_code_chars: 10000,
      })
      expect(await siteSettingsApi.getBot()).toMatchObject({
        bot_triggers_enabled: false,
        bot_trigger_min_interval_seconds: 1200,
        bot_trigger_script_max_code_chars: 20000,
      })
      expect(await siteSettingsApi.updateBot({ bot_triggers_enabled: false })).toEqual({
        saved: true,
      })
      expect(get.mock.calls).toEqual([
        ['/admin/site-settings?category=bot'],
        ['/admin/site-settings?category=bot'],
      ])
      expect(put).toHaveBeenCalledWith(
        '/admin/site-settings',
        { settings: { bot_triggers_enabled: false } },
        { silent: true },
      )
    } finally {
      get.mockRestore()
      put.mockRestore()
    }
  })

  it('propagates request errors unchanged', async () => {
    const error = new Error('request failed')
    const get = spyOn(api, 'get').mockRejectedValue(error)

    try {
      await expect(siteSettingsApi.getAll()).rejects.toBe(error)
    } finally {
      get.mockRestore()
    }
  })
})
