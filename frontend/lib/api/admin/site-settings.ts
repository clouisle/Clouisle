import { api } from '../client'
import type {
  SiteSetting,
  SiteSettings,
  GeneralSettings,
  SecuritySettings,
  StorageSettings,
  AutoNotificationConfig,
  BotSiteSettings,
  MemorySiteSettings,
  KnowledgeBaseImageSettings,
  WatermarkSettings,
  ThemeBrandingDisplay,
  ThemeMode,
} from '../site-settings'
import { DEFAULT_WATERMARK_CONTENT, WATERMARK_DEFAULTS, WATERMARK_LIMITS } from '@/lib/watermark'

export type {
  SiteSetting,
  SiteSettings,
  GeneralSettings,
  SecuritySettings,
  StorageSettings,
  AutoNotificationConfig,
  BotSiteSettings,
  MemorySiteSettings,
  KnowledgeBaseImageSettings,
  WatermarkSettings,
  ThemeBrandingDisplay,
  ThemeMode,
}


const HEX_COLOR_PATTERN = /^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/
const THEME_COLOR_KEYS = [
  'theme_primary_color',
  'theme_primary_foreground_color',
  'theme_background_color',
  'theme_foreground_color',
  'theme_card_color',
  'theme_card_foreground_color',
  'theme_border_color',
  'theme_ring_color',
  'theme_sidebar_color',
  'theme_sidebar_foreground_color',
  'theme_sidebar_primary_color',
  'theme_sidebar_primary_foreground_color',
  'theme_sidebar_accent_color',
  'theme_sidebar_accent_foreground_color',
  'theme_sidebar_border_color',
  'theme_navbar_color',
  'theme_navbar_foreground_color',
  'theme_navbar_hover_color',
  'theme_navbar_hover_foreground_color',
  'theme_accent_color',
  'theme_accent_foreground_color',
  'theme_muted_color',
  'theme_muted_foreground_color',
  'theme_chart_1_color',
  'theme_chart_2_color',
  'theme_chart_3_color',
  'theme_chart_4_color',
  'theme_chart_5_color',
] as const satisfies readonly (keyof GeneralSettings)[]

function normalizeThemeMode(value: unknown): ThemeMode {
  return value === 'light' || value === 'dark' || value === 'system' ? value : 'system'
}

function normalizeBrandingDisplay(value: unknown): ThemeBrandingDisplay {
  if (value === 'name_only' || value === 'icon_only' || value === 'hidden') {
    return value
  }
  return 'full'
}

function normalizeThemeColor(value: unknown): string {
  return typeof value === 'string' && HEX_COLOR_PATTERN.test(value.trim()) ? value.trim() : ''
}

function normalizeWatermarkInt(
  value: unknown,
  bounds: { min: number; max: number },
  fallback: number
): number {
  if (typeof value !== 'number' || !Number.isInteger(value)) return fallback
  return Math.min(Math.max(value, bounds.min), bounds.max)
}

export const siteSettingsApi = {
  async getAll(category?: string): Promise<Record<string, unknown>> {
    const params = category ? `?category=${category}` : ''
    const res = await api.get<SiteSettings>(`/admin/site-settings${params}`)
    return res.settings
  },

  async get(key: string): Promise<SiteSetting> {
    return api.get<SiteSetting>(`/admin/site-settings/${key}`)
  },

  async update(key: string, value: unknown): Promise<SiteSetting> {
    return api.put<SiteSetting>(`/admin/site-settings/${key}`, { value })
  },

  /**
   * `silent` suppresses the interceptor's generic toast for callers that
   * surface the failure themselves (field errors or a precise message).
   */
  async bulkUpdate(
    settings: Record<string, unknown>,
    options?: { silent?: boolean },
  ): Promise<Record<string, unknown>> {
    const res = await api.put<SiteSettings>('/admin/site-settings', { settings }, options)
    return res.settings
  },

  async reset(category?: string): Promise<Record<string, unknown>> {
    const params = category ? `?category=${category}` : ''
    const res = await api.post<SiteSettings>(`/admin/site-settings/reset${params}`, null)
    return res.settings
  },

  async getGeneral(): Promise<GeneralSettings> {
    const settings = await this.getAll('general')
    const themeColors = Object.fromEntries(
      THEME_COLOR_KEYS.map((key) => [key, normalizeThemeColor(settings[key])])
    ) as Pick<GeneralSettings, (typeof THEME_COLOR_KEYS)[number]>
    return {
      site_name: (settings.site_name as string) ?? 'Clouisle',
      site_description: (settings.site_description as string) ?? '',
      site_url: (settings.site_url as string) ?? '',
      site_icon: (settings.site_icon as string) ?? '',
      default_language: (settings.default_language as string) ?? 'en',
      auth_page_layout: settings.auth_page_layout === 'split' ? 'split' : 'centered',
      theme_mode: normalizeThemeMode(settings.theme_mode),
      ...themeColors,
      theme_branding_display: normalizeBrandingDisplay(settings.theme_branding_display),
      icp_record_number: (settings.icp_record_number as string) ?? '',
      icp_record_url: (settings.icp_record_url as string) ?? '',
      terms_enabled: (settings.terms_enabled as boolean) ?? false,
      terms_url: (settings.terms_url as string) ?? '',
      terms_text: (settings.terms_text as string) ?? '',
      privacy_enabled: (settings.privacy_enabled as boolean) ?? false,
      privacy_url: (settings.privacy_url as string) ?? '',
      privacy_text: (settings.privacy_text as string) ?? '',
      require_terms_acceptance_on_register: (settings.require_terms_acceptance_on_register as boolean) ?? false,
    }
  },

  async updateGeneral(data: Partial<GeneralSettings>): Promise<Record<string, unknown>> {
    return this.bulkUpdate(data)
  },

  async getSecurity(): Promise<SecuritySettings> {
    const settings = await this.getAll('security')
    const modelEndpointAllowlist = settings.model_endpoint_allowlist
    if (
      !Array.isArray(modelEndpointAllowlist)
      || !modelEndpointAllowlist.every((entry) => typeof entry === 'string')
    ) {
      throw new Error('Invalid model endpoint allowlist response')
    }
    const ssrfAllowedTargets = settings.ssrf_allowed_targets
    const safeSsrfAllowedTargets = Array.isArray(ssrfAllowedTargets)
      && ssrfAllowedTargets.every((entry) => typeof entry === 'string')
      ? ssrfAllowedTargets
      : []
    const sandboxNetworkAllowlist = settings.sandbox_network_allowlist
    if (
      !Array.isArray(sandboxNetworkAllowlist)
      || !sandboxNetworkAllowlist.every((entry) => typeof entry === 'string')
    ) {
      throw new Error('Invalid sandbox network allowlist response')
    }
    return {
      allow_registration: (settings.allow_registration as boolean) ?? true,
      require_approval: (settings.require_approval as boolean) ?? false,
      email_verification: (settings.email_verification as boolean) ?? true,
      allow_account_deletion: (settings.allow_account_deletion as boolean) ?? true,
      default_role_id: (settings.default_role_id as string) ?? '',
      default_team_id: (settings.default_team_id as string) ?? '',
      default_team_role: (settings.default_team_role as 'viewer' | 'member' | 'admin') ?? 'member',
      min_password_length: (settings.min_password_length as number) ?? 8,
      require_uppercase: (settings.require_uppercase as boolean) ?? true,
      require_number: (settings.require_number as boolean) ?? true,
      require_special_char: (settings.require_special_char as boolean) ?? false,
      session_timeout_days: (settings.session_timeout_days as number) ?? 30,
      single_session: (settings.single_session as boolean) ?? false,
      max_login_attempts: (settings.max_login_attempts as number) ?? 5,
      lockout_duration_minutes: (settings.lockout_duration_minutes as number) ?? 15,
      enable_captcha: (settings.enable_captcha as boolean) ?? false,
      password_expiration_enabled: (settings.password_expiration_enabled as boolean) ?? false,
      password_expiration_days: (settings.password_expiration_days as number) ?? 90,
      password_expiration_warning_days: (settings.password_expiration_warning_days as number) ?? 7,
      password_history_count: (settings.password_history_count as number) ?? 5,
      password_min_age_days: (settings.password_min_age_days as number) ?? 0,
      force_password_change_first_login: (settings.force_password_change_first_login as boolean) ?? false,
      require_totp: (settings.require_totp as boolean) ?? false,
      // Only an explicit false disables a restriction; missing or invalid values stay restricted.
      model_endpoint_allowlist_enabled: settings.model_endpoint_allowlist_enabled !== false,
      ssrf_protection_enabled: settings.ssrf_protection_enabled !== false,
      sandbox_network_allowlist_enabled: settings.sandbox_network_allowlist_enabled !== false,
      model_endpoint_allowlist: modelEndpointAllowlist as string[],
      ssrf_allowed_targets: safeSsrfAllowedTargets,
      sandbox_network_allowlist: sandboxNetworkAllowlist as string[],
    }
  },

  async updateSecurity(data: Partial<SecuritySettings>): Promise<Record<string, unknown>> {
    return this.bulkUpdate(data, { silent: true })
  },


  async archiveAuditLogs(): Promise<{ task_id: string; status: string }> {
    return api.post<{ task_id: string; status: string }>(
      '/admin/site-settings/archive-audit-logs',
      null,
      { silent: true },
    )
  },

  async getArchiveTaskStatus(taskId: string): Promise<{ task_id: string; status: string; message?: string; result?: { status: string; archived_count?: number; retention_days?: number; cutoff_date?: string }; error?: string }> {
    return api.get(`/admin/site-settings/archive-audit-logs/${taskId}`)
  },

  async getAutoNotifications(): Promise<AutoNotificationConfig> {
    return api.get<AutoNotificationConfig>('/admin/site-settings/auto-notifications')
  },

  async updateAutoNotifications(config: AutoNotificationConfig): Promise<AutoNotificationConfig> {
    return api.put<AutoNotificationConfig>('/admin/site-settings/auto-notifications', config)
  },

  async getMemory(): Promise<MemorySiteSettings> {
    const settings = await this.getAll('memory')
    return {
      memory_async_extraction_enabled: (settings.memory_async_extraction_enabled as boolean) ?? false,
      memory_extraction_model_id: (settings.memory_extraction_model_id as string) ?? '',
      memory_extraction_cooldown_seconds: (settings.memory_extraction_cooldown_seconds as number) ?? 180,
      memory_extraction_max_pending_turns: (settings.memory_extraction_max_pending_turns as number) ?? 6,
    }
  },

  async updateMemory(data: Partial<MemorySiteSettings>): Promise<Record<string, unknown>> {
    return this.bulkUpdate(data, { silent: true })
  },

  async getBot(): Promise<BotSiteSettings> {
    const settings = await this.getAll('bot')
    return {
      bot_triggers_enabled: (settings.bot_triggers_enabled as boolean) ?? true,
      bot_trigger_max_active_per_user: (settings.bot_trigger_max_active_per_user as number) ?? 10,
      bot_trigger_min_interval_seconds: (settings.bot_trigger_min_interval_seconds as number) ?? 900,
      bot_trigger_default_interval_seconds: (settings.bot_trigger_default_interval_seconds as number) ?? 1800,
      bot_trigger_sweep_batch_size: (settings.bot_trigger_sweep_batch_size as number) ?? 50,
      bot_trigger_sweep_concurrency: (settings.bot_trigger_sweep_concurrency as number) ?? 5,
      bot_trigger_inactive_pause_days: (settings.bot_trigger_inactive_pause_days as number) ?? 30,
      bot_trigger_inactive_grace_hours: (settings.bot_trigger_inactive_grace_hours as number) ?? 24,
      bot_trigger_scripts_enabled: (settings.bot_trigger_scripts_enabled as boolean) ?? true,
      bot_trigger_script_timeout_seconds: (settings.bot_trigger_script_timeout_seconds as number) ?? 10,
      bot_trigger_script_allow_network: (settings.bot_trigger_script_allow_network as boolean) ?? false,
      bot_trigger_script_max_code_chars: (settings.bot_trigger_script_max_code_chars as number) ?? 10000,
    }
  },

  async updateBot(data: Partial<BotSiteSettings>): Promise<Record<string, unknown>> {
    return this.bulkUpdate(data, { silent: true })
  },

  async getKnowledgeBaseImages(): Promise<KnowledgeBaseImageSettings> {
    const settings = await this.getAll('knowledge_base_images')
    return {
      kb_image_understanding_enabled: (settings.kb_image_understanding_enabled as boolean) ?? false,
      kb_image_understanding_model_id: (settings.kb_image_understanding_model_id as string) ?? '',
      kb_image_ocr_model_id: (settings.kb_image_ocr_model_id as string) ?? '',
      kb_image_understanding_allow_external: (settings.kb_image_understanding_allow_external as boolean) ?? false,
      kb_image_understanding_max_images: (settings.kb_image_understanding_max_images as number) ?? 8,
      kb_image_understanding_max_image_bytes: (settings.kb_image_understanding_max_image_bytes as number) ?? 10485760,
      kb_image_understanding_max_image_pixels: (settings.kb_image_understanding_max_image_pixels as number) ?? 20000000,
      kb_image_understanding_concurrency: (settings.kb_image_understanding_concurrency as number) ?? 2,
    }
  },

  async updateKnowledgeBaseImages(data: Partial<KnowledgeBaseImageSettings>): Promise<Record<string, unknown>> {
    return this.bulkUpdate(data, { silent: true })
  },

  async getWatermark(): Promise<WatermarkSettings> {
    const settings = await this.getAll('watermark')
    const content = settings.watermark_content
    return {
      watermark_enabled: settings.watermark_enabled === true,
      watermark_content:
        typeof content === 'string' && content.trim()
          ? content
          : DEFAULT_WATERMARK_CONTENT,
      watermark_opacity: normalizeWatermarkInt(
        settings.watermark_opacity,
        WATERMARK_LIMITS.opacity,
        WATERMARK_DEFAULTS.opacity
      ),
      watermark_font_size: normalizeWatermarkInt(
        settings.watermark_font_size,
        WATERMARK_LIMITS.fontSize,
        WATERMARK_DEFAULTS.fontSize
      ),
      watermark_rotation: normalizeWatermarkInt(
        settings.watermark_rotation,
        WATERMARK_LIMITS.rotation,
        WATERMARK_DEFAULTS.rotation
      ),
      watermark_gap: normalizeWatermarkInt(
        settings.watermark_gap,
        WATERMARK_LIMITS.gap,
        WATERMARK_DEFAULTS.gap
      ),
      watermark_color: normalizeThemeColor(settings.watermark_color),
    }
  },

  async updateWatermark(data: Partial<WatermarkSettings>): Promise<Record<string, unknown>> {
    return this.bulkUpdate(data, { silent: true })
  },
}
