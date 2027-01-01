from typing import Any, Optional, TypedDict

from tortoise import fields, models
from app.core.model_endpoint_policy import (
    DEFAULT_MODEL_ENDPOINT_ALLOWLIST,
    MODEL_ENDPOINT_ALLOWLIST_ENABLED_SETTING,
)
from app.core.network_security import SSRF_PROTECTION_ENABLED_SETTING
from app.core.sandbox_network_policy import (
    DEFAULT_SANDBOX_NETWORK_ALLOWLIST,
    SANDBOX_NETWORK_ALLOWLIST_ENABLED_SETTING,
)

RESTRICTION_SWITCH_KEYS = frozenset(
    {
        MODEL_ENDPOINT_ALLOWLIST_ENABLED_SETTING,
        SSRF_PROTECTION_ENABLED_SETTING,
        SANDBOX_NETWORK_ALLOWLIST_ENABLED_SETTING,
    }
)


class SiteSetting(models.Model):
    """站点设置模型 - 键值对存储"""

    id = fields.UUIDField(primary_key=True)
    key = fields.CharField(max_length=100, unique=True, description="Setting key")
    value = fields.TextField(
        null=True, description="Setting value (JSON string for complex types)"
    )
    value_type = fields.CharField(
        max_length=20, default="string", description="string, int, bool, json"
    )
    category = fields.CharField(
        max_length=50, default="general", description="Setting category"
    )
    description = fields.CharField(max_length=255, null=True)
    is_public = fields.BooleanField(
        default=False, description="If True, visible to unauthenticated users"
    )
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "site_settings"

    def __str__(self):
        return f"{self.key}={self.value}"

    @classmethod
    async def get_value(cls, key: str, default=None):
        """Get setting value with type conversion"""
        setting = await cls.filter(key=key).first()
        if not setting:
            return default
        return cls._convert_setting_value(key, setting.value, setting.value_type)

    @classmethod
    async def get_values(cls, defaults: dict[str, Any]) -> dict[str, Any]:
        """Get several settings in one query, preserving per-key defaults."""
        rows = {s.key: s for s in await cls.filter(key__in=list(defaults))}
        return {
            key: (
                cls._convert_setting_value(key, row.value, row.value_type)
                if (row := rows.get(key))
                else default
            )
            for key, default in defaults.items()
        }

    @classmethod
    def _convert_setting_value(
        cls, key: str, value: Optional[str], value_type: str
    ) -> Any:
        """Convert a stored value; corrupt restriction switches stay fail-closed."""
        if key in RESTRICTION_SWITCH_KEYS and (
            value_type != "bool" or value not in {"true", "false"}
        ):
            return True
        return cls._convert_value(value, value_type)

    @classmethod
    async def set_value(
        cls,
        key: str,
        value: Any,
        value_type: str = "string",
        category: Optional[str] = "general",
        description: Optional[str] = None,
        is_public: bool = False,
    ):
        """Set setting value"""
        import json

        # Convert value to string for storage
        str_value: Optional[str]
        if value_type == "bool":
            str_value = "true" if value else "false"
        elif value_type == "json":
            str_value = json.dumps(value) if value is not None else None
        else:
            str_value = str(value) if value is not None else None

        setting, created = await cls.get_or_create(
            key=key,
            defaults={
                "value": str_value,
                "value_type": value_type,
                "category": category,
                "description": description,
                "is_public": is_public,
            },
        )
        if not created:
            setting.value = str_value  # type: ignore[assignment]
            setting.value_type = str(value_type)
            if category is not None:
                setting.category = category  # type: ignore[assignment]
            if description is not None:
                setting.description = description
            setting.is_public = is_public
            await setting.save()
        if key == "default_language":
            try:
                from app.core.i18n import set_default_language_cache

                set_default_language_cache(str(value) if value is not None else None)
            except Exception:
                pass
        return setting

    @classmethod
    async def get_all_by_category(
        cls, category: Optional[str] = None, public_only: bool = False
    ) -> dict[str, Any]:
        """Get all settings, optionally filtered by category"""
        query = cls.all()
        if category:
            query = query.filter(category=category)
        if public_only:
            query = query.filter(is_public=True)

        settings = await query
        return {
            s.key: cls._convert_setting_value(s.key, s.value, s.value_type)
            for s in settings
        }

    @staticmethod
    def _convert_value(value: Optional[str], value_type: str) -> Any:
        """Convert string value to appropriate type"""
        import json

        if value is None:
            return None

        if value_type == "int":
            return int(value)
        elif value_type == "bool":
            return value.lower() in ("true", "1", "yes")
        elif value_type == "json":
            return json.loads(value)
        else:
            return value


class SettingConfig(TypedDict):
    value: Any
    type: str
    category: str
    public: bool
    desc: str


KB_DOCUMENT_DEFAULT_MAX_UPLOAD_SIZE_MB = 50
KB_DOCUMENT_MIN_MAX_UPLOAD_SIZE_MB = 1
KB_DOCUMENT_MAX_MAX_UPLOAD_SIZE_MB = 1024

WATERMARK_DEFAULT_CONTENT = "{username} {date} {time}"
WATERMARK_CONTENT_MAX_LENGTH = 200
WATERMARK_INTEGER_BOUNDS = {
    "watermark_opacity": (1, 100),
    "watermark_font_size": (4, 200),
    "watermark_rotation": (-180, 180),
    "watermark_gap": (0, 2000),
}


# Default settings definitions
DEFAULT_SETTINGS: dict[str, SettingConfig] = {
    # Retrieval rollout (private, mutable operator controls)
    "retrieval_hybrid_mode": {
        "value": "rollout",
        "type": "string",
        "category": "retrieval",
        "public": False,
        "desc": "Hybrid retrieval mode: rollout, enabled, or disabled",
    },
    "retrieval_hybrid_team_ids": {
        "value": [],
        "type": "json",
        "category": "retrieval",
        "public": False,
        "desc": "Team IDs explicitly included in hybrid retrieval rollout",
    },
    "retrieval_hybrid_percentage": {
        "value": 100,
        "type": "int",
        "category": "retrieval",
        "public": False,
        "desc": "Deterministic hybrid retrieval rollout percentage",
    },
    # General
    "site_name": {
        "value": "Clouisle",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Site name",
    },
    "site_description": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Site description",
    },
    "site_url": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Site URL",
    },
    "site_icon": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Site icon URL",
    },
    "default_language": {
        "value": "en",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Default language for system messages (en, zh)",
    },
    "auth_page_layout": {
        "value": "centered",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Authentication page layout (centered, split)",
    },
    "theme_mode": {
        "value": "system",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_mode.description",
    },
    "theme_primary_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_primary_color.description",
    },
    "theme_primary_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_primary_foreground_color.description",
    },
    "theme_background_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_background_color.description",
    },
    "theme_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_foreground_color.description",
    },
    "theme_card_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_card_color.description",
    },
    "theme_card_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_card_foreground_color.description",
    },
    "theme_border_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_border_color.description",
    },
    "theme_ring_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_ring_color.description",
    },
    "theme_sidebar_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_color.description",
    },
    "theme_sidebar_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_foreground_color.description",
    },
    "theme_sidebar_primary_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_primary_color.description",
    },
    "theme_sidebar_primary_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_primary_foreground_color.description",
    },
    "theme_sidebar_accent_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_accent_color.description",
    },
    "theme_sidebar_accent_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_accent_foreground_color.description",
    },
    "theme_sidebar_border_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_sidebar_border_color.description",
    },
    "theme_navbar_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_navbar_color.description",
    },
    "theme_navbar_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_navbar_foreground_color.description",
    },
    "theme_navbar_hover_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_navbar_hover_color.description",
    },
    "theme_navbar_hover_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_navbar_hover_foreground_color.description",
    },
    "theme_accent_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_accent_color.description",
    },
    "theme_accent_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_accent_foreground_color.description",
    },
    "theme_muted_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_muted_color.description",
    },
    "theme_muted_foreground_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_muted_foreground_color.description",
    },
    "theme_chart_1_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_chart_1_color.description",
    },
    "theme_chart_2_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_chart_2_color.description",
    },
    "theme_chart_3_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_chart_3_color.description",
    },
    "theme_chart_4_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_chart_4_color.description",
    },
    "theme_chart_5_color": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_chart_5_color.description",
    },
    "theme_branding_display": {
        "value": "full",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "site_settings.theme_branding_display.description",
    },
    "icp_record_number": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "ICP record number",
    },
    "icp_record_url": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "ICP record URL",
    },
    "terms_enabled": {
        "value": False,
        "type": "bool",
        "category": "general",
        "public": True,
        "desc": "Show terms of service entry",
    },
    "terms_url": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Terms of service URL",
    },
    "terms_text": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Terms of service text",
    },
    "privacy_enabled": {
        "value": False,
        "type": "bool",
        "category": "general",
        "public": True,
        "desc": "Show privacy policy entry",
    },
    "privacy_url": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Privacy policy URL",
    },
    "privacy_text": {
        "value": "",
        "type": "string",
        "category": "general",
        "public": True,
        "desc": "Privacy policy text",
    },
    "require_terms_acceptance_on_register": {
        "value": False,
        "type": "bool",
        "category": "general",
        "public": True,
        "desc": "Require terms acceptance during registration",
    },
    # Registration & Security
    "allow_registration": {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": True,
        "desc": "Allow user registration",
    },
    "require_approval": {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": True,
        "desc": "Require admin approval for new users",
    },
    "email_verification": {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": True,
        "desc": "Require email verification",
    },
    "allow_account_deletion": {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": True,
        "desc": "Allow users to delete their own account",
    },
    "default_role_id": {
        "value": "",
        "type": "string",
        "category": "security",
        "public": False,
        "desc": "Default role ID for new users",
    },
    "default_team_id": {
        "value": "",
        "type": "string",
        "category": "security",
        "public": False,
        "desc": "Default team ID for new users",
    },
    "default_team_role": {
        "value": "member",
        "type": "string",
        "category": "security",
        "public": False,
        "desc": "Default team role for new users",
    },
    # Security
    MODEL_ENDPOINT_ALLOWLIST_ENABLED_SETTING: {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Enforce the model endpoint allowlist",
    },
    SSRF_PROTECTION_ENABLED_SETTING: {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Enforce outbound SSRF protection with configured exemptions",
    },
    SANDBOX_NETWORK_ALLOWLIST_ENABLED_SETTING: {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Enforce sandbox egress restrictions",
    },
    "model_endpoint_allowlist": {
        "value": DEFAULT_MODEL_ENDPOINT_ALLOWLIST,
        "type": "json",
        "category": "security",
        "public": False,
        "desc": "model_endpoint_allowlist_description",
    },
    "ssrf_allowed_targets": {
        "value": [],
        "type": "json",
        "category": "security",
        "public": False,
        "desc": "ssrf_allowed_targets_description",
    },
    "sandbox_network_allowlist": {
        "value": DEFAULT_SANDBOX_NETWORK_ALLOWLIST,
        "type": "json",
        "category": "security",
        "public": False,
        "desc": "sandbox_network_allowlist_description",
    },
    "min_password_length": {
        "value": 8,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Minimum password length",
    },
    "require_uppercase": {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Require uppercase in password",
    },
    "require_number": {
        "value": True,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Require number in password",
    },
    "require_special_char": {
        "value": False,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Require special character in password",
    },
    "session_timeout_days": {
        "value": 30,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Session timeout in days",
    },
    "single_session": {
        "value": False,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Allow only single session per user",
    },
    "max_login_attempts": {
        "value": 5,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Max login attempts before lockout",
    },
    "lockout_duration_minutes": {
        "value": 15,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Account lockout duration in minutes",
    },
    "enable_captcha": {
        "value": False,
        "type": "bool",
        "category": "security",
        "public": True,
        "desc": "Enable captcha on login",
    },
    # Password Expiration
    "password_expiration_enabled": {
        "value": False,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Enable password expiration policy",
    },
    "password_expiration_days": {
        "value": 90,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Password expiration period in days",
    },
    "password_expiration_warning_days": {
        "value": 7,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Warning period before expiration in days",
    },
    "password_history_count": {
        "value": 5,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Number of previous passwords to check",
    },
    "password_min_age_days": {
        "value": 0,
        "type": "int",
        "category": "security",
        "public": False,
        "desc": "Minimum password age in days before change allowed",
    },
    "force_password_change_first_login": {
        "value": False,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Force password change on first login",
    },
    "require_totp": {
        "value": False,
        "type": "bool",
        "category": "security",
        "public": False,
        "desc": "Require all users to enable TOTP two-factor authentication",
    },
    # Storage
    "audit_log_retention_days": {
        "value": 365,
        "type": "int",
        "category": "storage",
        "public": False,
        "desc": "Audit log retention days (30-3650)",
    },
    "audit_log_archive_path": {
        "value": "/var/log/clouisle/audit_archives",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "Archive file storage path",
    },
    "document_history_retention_days": {
        "value": 365,
        "type": "int",
        "category": "storage",
        "public": False,
        "desc": "Colsland document operation-log hot retention days (30-3650)",
    },
    "document_history_archive_enabled": {
        "value": True,
        "type": "bool",
        "category": "storage",
        "public": False,
        "desc": "Archive document history updates older than the retention window",
    },
    "kb_document_max_upload_size_mb": {
        "value": KB_DOCUMENT_DEFAULT_MAX_UPLOAD_SIZE_MB,
        "type": "int",
        "category": "storage",
        "public": True,
        "desc": "Knowledge base document max upload size in MB (1-1024)",
    },
    "upload_storage_backend": {
        "value": "local",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "Upload storage backend (local or object)",
    },
    "object_storage_endpoint": {
        "value": "",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "S3-compatible object storage endpoint",
    },
    "object_storage_bucket": {
        "value": "",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "Object storage bucket for uploaded files",
    },
    "object_storage_region": {
        "value": "",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "Object storage region",
    },
    "object_storage_access_key": {
        "value": "",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "Object storage access key",
    },
    "object_storage_secret_key": {
        "value": "",
        "type": "string",
        "category": "storage",
        "public": False,
        "desc": "Object storage secret key",
    },
    "object_storage_force_path_style": {
        "value": True,
        "type": "bool",
        "category": "storage",
        "public": False,
        "desc": "Use path-style S3 object storage URLs",
    },
    "object_storage_secure": {
        "value": True,
        "type": "bool",
        "category": "storage",
        "public": False,
        "desc": "Use HTTPS for object storage endpoint when no scheme is provided",
    },
    # Audit Alert
    "audit_alert_enabled": {
        "value": True,
        "type": "bool",
        "category": "audit",
        "public": False,
        "desc": "Enable audit log alerts",
    },
    "audit_alert_webhook": {
        "value": "",
        "type": "string",
        "category": "audit",
        "public": False,
        "desc": "Webhook URL for audit alerts",
    },
    "audit_alert_failed_login_threshold": {
        "value": 5,
        "type": "int",
        "category": "audit",
        "public": False,
        "desc": "Failed login attempts threshold for alert",
    },
    "audit_alert_failed_login_window": {
        "value": 5,
        "type": "int",
        "category": "audit",
        "public": False,
        "desc": "Time window in minutes for failed login detection",
    },
    "audit_alert_bulk_deletion_threshold": {
        "value": 10,
        "type": "int",
        "category": "audit",
        "public": False,
        "desc": "Bulk deletion threshold for alert",
    },
    # SSO Settings
    "sso_enabled": {
        "value": False,
        "type": "bool",
        "category": "integration",
        "public": True,
        "desc": "Enable SSO authentication",
    },
    "sso_allow_password_login": {
        "value": True,
        "type": "bool",
        "category": "integration",
        "public": True,
        "desc": "Allow password-based login when SSO is enabled",
    },
    "sso_auto_create_users": {
        "value": True,
        "type": "bool",
        "category": "integration",
        "public": False,
        "desc": "Automatically create users from SSO providers",
    },
    "sso_require_approval": {
        "value": False,
        "type": "bool",
        "category": "integration",
        "public": False,
        "desc": "Require admin approval for SSO-created users",
    },
    "sso_match_by_email": {
        "value": True,
        "type": "bool",
        "category": "integration",
        "public": False,
        "desc": "Match existing users by email address",
    },
    # Auto Notification Settings
    "auto_notification_config": {
        "value": {
            "channels": [],  # Global channels for all enabled notifications
            "enabled_types": [
                "team.member_added",
                "team.member_removed",
                "team.role_changed",
                "team.ownership_transferred",
                "team.model_granted",
                "team.model_revoked",
                "user.activated",
                "user.deactivated",
                "user.password_reset",
                "user.pending_approval",
                "kb.doc_indexed",
                "kb.doc_failed",
                "workflow.run_failed",
                "workflow.pause_pending",
                "tool.approval_pending",
                "apikey.expiring",
                "apikey.expired",
                "security.login_anomaly",
                "security.account_locked",
                "security.password_changed",
            ],
        },
        "type": "json",
        "category": "notification",
        "public": False,
        "desc": "Auto notification configuration",
    },
    # Memory
    "memory_async_extraction_enabled": {
        "value": False,
        "type": "bool",
        "category": "memory",
        "public": False,
        "desc": "Enable asynchronous background memory extraction from conversations",
    },
    "memory_extraction_model_id": {
        "value": "",
        "type": "string",
        "category": "memory",
        "public": False,
        "desc": "Model ID used for asynchronous memory extraction (empty for fallback)",
    },
    "memory_extraction_cooldown_seconds": {
        "value": 180,
        "type": "int",
        "category": "memory",
        "public": False,
        "desc": "Cooldown window in seconds before background memory extraction is triggered",
    },
    "memory_extraction_max_pending_turns": {
        "value": 6,
        "type": "int",
        "category": "memory",
        "public": False,
        "desc": "Maximum pending unextracted conversation turns before triggering background extraction immediately",
    },
    # Knowledge-base image understanding
    "kb_image_understanding_enabled": {
        "value": False,
        "type": "bool",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Enable image understanding during new knowledge-base document processing",
    },
    "kb_image_understanding_model_id": {
        "value": "",
        "type": "string",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Enabled chat model with image input for knowledge-base image understanding",
    },
    "kb_image_ocr_model_id": {
        "value": "",
        "type": "string",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Optional dedicated OCR model used only for text extraction; empty reuses the vision model",
    },
    "kb_image_understanding_allow_external": {
        "value": False,
        "type": "bool",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Allow fetching external image URLs during knowledge-base processing",
    },
    "kb_image_understanding_max_images": {
        "value": 8,
        "type": "int",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Maximum images analyzed per knowledge-base document (1-20)",
    },
    "kb_image_understanding_max_image_bytes": {
        "value": 10485760,
        "type": "int",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Maximum image size in bytes (1-52428800)",
    },
    "kb_image_understanding_max_image_pixels": {
        "value": 20000000,
        "type": "int",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Maximum total pixels per image (1-40000000)",
    },
    "kb_image_understanding_concurrency": {
        "value": 2,
        "type": "int",
        "category": "knowledge_base_images",
        "public": False,
        "desc": "Maximum concurrent image understanding requests per document (1-8)",
    },
    # Watermark
    "watermark_enabled": {
        "value": False,
        "type": "bool",
        "category": "watermark",
        "public": True,
        "desc": "Show a global watermark overlay on signed-in pages",
    },
    "watermark_content": {
        "value": WATERMARK_DEFAULT_CONTENT,
        "type": "string",
        "category": "watermark",
        "public": True,
        "desc": "Watermark text template: {username}, {email}, {site_name}, {date}, {time}",
    },
    "watermark_opacity": {
        "value": 10,
        "type": "int",
        "category": "watermark",
        "public": True,
        "desc": "Watermark opacity percentage (1-100)",
    },
    "watermark_font_size": {
        "value": 16,
        "type": "int",
        "category": "watermark",
        "public": True,
        "desc": "Watermark font size in pixels (4-200)",
    },
    "watermark_rotation": {
        "value": -22,
        "type": "int",
        "category": "watermark",
        "public": True,
        "desc": "Watermark rotation in degrees (-180-180)",
    },
    "watermark_gap": {
        "value": 120,
        "type": "int",
        "category": "watermark",
        "public": True,
        "desc": "Watermark tile spacing in pixels (0-2000)",
    },
    "watermark_color": {
        "value": "",
        "type": "string",
        "category": "watermark",
        "public": True,
        "desc": "Watermark text color (empty = theme foreground)",
    },
    # Colsland Bot watch triggers
    "bot_triggers_enabled": {
        "value": True,
        "type": "bool",
        "category": "bot",
        "public": False,
        "desc": "Enable creating and sweeping Colsland Bot watch rules",
    },
    "bot_trigger_max_active_per_user": {
        "value": 10,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Maximum number of active watch rules per user (1-200)",
    },
    "bot_trigger_min_interval_seconds": {
        "value": 900,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Minimum polling/cron interval in seconds (60-86400)",
    },
    "bot_trigger_default_interval_seconds": {
        "value": 1800,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Default polling interval in seconds when unspecified (60-604800)",
    },
    "bot_trigger_sweep_batch_size": {
        "value": 50,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Maximum due watch rules claimed per Beat sweep (1-500)",
    },
    "bot_trigger_sweep_concurrency": {
        "value": 5,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Maximum concurrent watch rule evaluations per sweep (1-32)",
    },
    "bot_trigger_inactive_pause_days": {
        "value": 30,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Auto-pause recurring rules/schedules after N inactive days (0 = disabled, max 365)",
    },
    "bot_trigger_inactive_grace_hours": {
        "value": 24,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Grace period in hours after pre-pause warning before pausing (0 = immediate, max 168)",
    },
    "bot_trigger_scripts_enabled": {
        "value": True,
        "type": "bool",
        "category": "bot",
        "public": False,
        "desc": "Allow sandboxed Python/JavaScript scripts as Colsland Bot watch triggers",
    },
    "bot_trigger_script_timeout_seconds": {
        "value": 10,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Default execution timeout in seconds for watch trigger scripts when unspecified (1-600)",
    },
    "bot_trigger_script_allow_network": {
        "value": False,
        "type": "bool",
        "category": "bot",
        "public": False,
        "desc": "Allow watch trigger scripts to make direct outbound HTTP calls via egress allowlist",
    },
    "bot_trigger_script_max_code_chars": {
        "value": 10000,
        "type": "int",
        "category": "bot",
        "public": False,
        "desc": "Maximum character length for a watch trigger script (200-65536)",
    },
}


BOT_TRIGGER_INTEGER_BOUNDS: dict[str, tuple[int, int]] = {
    "bot_trigger_max_active_per_user": (1, 200),
    "bot_trigger_min_interval_seconds": (60, 86_400),
    "bot_trigger_default_interval_seconds": (60, 604_800),
    "bot_trigger_sweep_batch_size": (1, 500),
    "bot_trigger_sweep_concurrency": (1, 32),
    "bot_trigger_inactive_pause_days": (0, 365),
    "bot_trigger_inactive_grace_hours": (0, 168),
    "bot_trigger_script_timeout_seconds": (1, 600),
    "bot_trigger_script_max_code_chars": (200, 65_536),
}

BOT_TRIGGER_SETTING_DEFAULTS = {
    key: config["value"]
    for key, config in DEFAULT_SETTINGS.items()
    if config["category"] == "bot"
}


WATERMARK_SETTING_DEFAULTS = {
    key: config["value"]
    for key, config in DEFAULT_SETTINGS.items()
    if config["category"] == "watermark"
}


async def init_default_settings():
    """Initialize missing settings and backfill an empty public site URL."""
    from app.core.config import settings

    for key, config in DEFAULT_SETTINGS.items():
        existing = await SiteSetting.filter(key=key).first()
        if key == "site_url":
            seed = settings.FRONTEND_URL.strip().rstrip("/")
            if existing is None:
                existing, _ = await SiteSetting.get_or_create(
                    key=key,
                    defaults={
                        "value": seed,
                        "value_type": config["type"],
                        "category": config["category"],
                        "description": config["desc"],
                        "is_public": config["public"],
                    },
                )
            if seed and not existing.value:
                # Do not overwrite a value saved concurrently by an administrator.
                await SiteSetting.filter(key=key, value=existing.value).update(
                    value=seed
                )
        elif existing is None:
            await SiteSetting.set_value(
                key=key,
                value=config["value"],
                value_type=config["type"],
                category=config["category"],
                description=config["desc"],
                is_public=config["public"],
            )
