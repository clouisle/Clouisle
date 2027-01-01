import { api } from './client'

export type AuthPageLayout = 'centered' | 'split'
export type ThemeMode = 'system' | 'light' | 'dark'
export type ThemeBrandingDisplay = 'full' | 'name_only' | 'icon_only' | 'hidden'

export interface SiteSetting {
  key: string
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  value: any
  value_type: string
  category: string
  description?: string
  is_public: boolean
}

export interface SiteSettings {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  settings: Record<string, any>
}

export interface PublicSiteSettings {
  site_name: string
  site_description: string
  site_url: string
  site_icon: string
  default_language?: string
  auth_page_layout: AuthPageLayout
  theme_mode: ThemeMode
  theme_primary_color: string
  theme_primary_foreground_color: string
  theme_background_color: string
  theme_foreground_color: string
  theme_card_color: string
  theme_card_foreground_color: string
  theme_border_color: string
  theme_ring_color: string
  theme_sidebar_color: string
  theme_sidebar_foreground_color: string
  theme_sidebar_primary_color: string
  theme_sidebar_primary_foreground_color: string
  theme_sidebar_accent_color: string
  theme_sidebar_accent_foreground_color: string
  theme_sidebar_border_color: string
  theme_navbar_color: string
  theme_navbar_foreground_color: string
  theme_navbar_hover_color: string
  theme_navbar_hover_foreground_color: string
  theme_accent_color: string
  theme_accent_foreground_color: string
  theme_muted_color: string
  theme_muted_foreground_color: string
  theme_chart_1_color: string
  theme_chart_2_color: string
  theme_chart_3_color: string
  theme_chart_4_color: string
  theme_chart_5_color: string
  theme_branding_display: ThemeBrandingDisplay
  icp_record_number: string
  icp_record_url: string
  terms_enabled: boolean
  terms_url: string
  terms_text: string
  privacy_enabled: boolean
  privacy_url: string
  privacy_text: string
  require_terms_acceptance_on_register: boolean
  allow_registration: boolean
  require_approval: boolean
  email_verification: boolean
  enable_captcha: boolean
  allow_account_deletion: boolean
  sso_enabled: boolean
  sso_allow_password_login: boolean
  kb_document_max_upload_size_mb: number
  watermark_enabled: boolean
  watermark_content: string
  watermark_opacity: number
  watermark_font_size: number
  watermark_rotation: number
  watermark_gap: number
  watermark_color: string
}

export interface GeneralSettings {
  site_name: string
  site_description: string
  site_url: string
  site_icon: string
  default_language: string
  auth_page_layout: AuthPageLayout
  theme_mode: ThemeMode
  theme_primary_color: string
  theme_primary_foreground_color: string
  theme_background_color: string
  theme_foreground_color: string
  theme_card_color: string
  theme_card_foreground_color: string
  theme_border_color: string
  theme_ring_color: string
  theme_sidebar_color: string
  theme_sidebar_foreground_color: string
  theme_sidebar_primary_color: string
  theme_sidebar_primary_foreground_color: string
  theme_sidebar_accent_color: string
  theme_sidebar_accent_foreground_color: string
  theme_sidebar_border_color: string
  theme_navbar_color: string
  theme_navbar_foreground_color: string
  theme_navbar_hover_color: string
  theme_navbar_hover_foreground_color: string
  theme_accent_color: string
  theme_accent_foreground_color: string
  theme_muted_color: string
  theme_muted_foreground_color: string
  theme_chart_1_color: string
  theme_chart_2_color: string
  theme_chart_3_color: string
  theme_chart_4_color: string
  theme_chart_5_color: string
  theme_branding_display: ThemeBrandingDisplay
  icp_record_number: string
  icp_record_url: string
  terms_enabled: boolean
  terms_url: string
  terms_text: string
  privacy_enabled: boolean
  privacy_url: string
  privacy_text: string
  require_terms_acceptance_on_register: boolean
}

export interface SecuritySettings {
  allow_registration: boolean
  require_approval: boolean
  email_verification: boolean
  allow_account_deletion: boolean
  default_role_id: string
  default_team_id: string
  default_team_role: 'viewer' | 'member' | 'admin'
  min_password_length: number
  require_uppercase: boolean
  require_number: boolean
  require_special_char: boolean
  session_timeout_days: number
  single_session: boolean
  max_login_attempts: number
  lockout_duration_minutes: number
  enable_captcha: boolean
  // Password expiration
  password_expiration_enabled: boolean
  password_expiration_days: number
  password_expiration_warning_days: number
  password_history_count: number
  password_min_age_days: number
  force_password_change_first_login: boolean
  // TOTP
  require_totp: boolean
  model_endpoint_allowlist_enabled: boolean
  ssrf_protection_enabled: boolean
  sandbox_network_allowlist_enabled: boolean
  model_endpoint_allowlist: string[]
  ssrf_allowed_targets: string[]
  sandbox_network_allowlist: string[]
}

export interface EmailSettings {
  smtp_enabled: boolean
  smtp_host: string
  smtp_port: number
  smtp_encryption: 'none' | 'ssl' | 'tls'
  smtp_username: string
  smtp_password: string
  email_from_name: string
  email_from_address: string
}


export interface WebhookSettings {
  webhook_enabled: boolean
  webhook_url: string
  webhook_method: 'POST' | 'GET'
  webhook_headers: Record<string, string>
  webhook_body_template: string
  webhook_secret: string
}

export interface StorageSettings {
  audit_log_retention_days: number
  audit_log_archive_path: string
  kb_document_max_upload_size_mb: number
  upload_storage_backend: 'local' | 'object'
  object_storage_endpoint: string
  object_storage_bucket: string
  object_storage_region: string
  object_storage_access_key: string
  object_storage_secret_key: string
  object_storage_force_path_style: boolean
  object_storage_secure: boolean
}

export interface AutoNotificationConfig {
  channels: string[]  // Global channels for all enabled notifications
  enabled_types: string[]  // Enabled notification types
}

export interface MemorySiteSettings {
  memory_async_extraction_enabled: boolean
  memory_extraction_model_id: string
  memory_extraction_cooldown_seconds: number
  memory_extraction_max_pending_turns: number
}

export interface BotSiteSettings {
  bot_triggers_enabled: boolean
  bot_trigger_max_active_per_user: number
  bot_trigger_min_interval_seconds: number
  bot_trigger_default_interval_seconds: number
  bot_trigger_sweep_batch_size: number
  bot_trigger_sweep_concurrency: number
  bot_trigger_inactive_pause_days: number
  bot_trigger_inactive_grace_hours: number
  bot_trigger_scripts_enabled: boolean
  bot_trigger_script_timeout_seconds: number
  bot_trigger_script_allow_network: boolean
  bot_trigger_script_max_code_chars: number
}

export interface KnowledgeBaseImageSettings {
  kb_image_understanding_enabled: boolean
  kb_image_understanding_model_id: string
  kb_image_ocr_model_id: string
  kb_image_understanding_allow_external: boolean
  kb_image_understanding_max_images: number
  kb_image_understanding_max_image_bytes: number
  kb_image_understanding_max_image_pixels: number
  kb_image_understanding_concurrency: number
}

export interface WatermarkSettings {
  watermark_enabled: boolean
  watermark_content: string
  watermark_opacity: number
  watermark_font_size: number
  watermark_rotation: number
  watermark_gap: number
  watermark_color: string
}

export const siteSettingsApi = {
  /**
   * Get public site settings (no auth required)
   */
  async getPublic(): Promise<PublicSiteSettings> {
    return api.get<PublicSiteSettings>('/site-settings/public')
  },
}
