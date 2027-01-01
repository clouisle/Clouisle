import json
from typing import Any, NoReturn, Optional, cast
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.deps import PermissionChecker
from app.models import (
    SiteSetting,
    DEFAULT_SETTINGS,
    User,
    Team,
    KB_DOCUMENT_MIN_MAX_UPLOAD_SIZE_MB,
    KB_DOCUMENT_MAX_MAX_UPLOAD_SIZE_MB,
)
from app.models.model import Model
from app.models.notification import AutoNotificationType
from app.models.site_setting import (
    BOT_TRIGGER_INTEGER_BOUNDS,
    RESTRICTION_SWITCH_KEYS,
    WATERMARK_CONTENT_MAX_LENGTH,
    WATERMARK_INTEGER_BOUNDS,
)
from app.schemas.site_setting import (
    SiteSettingResponse,
    SiteSettingUpdate,
    SiteSettingBulkUpdate,
    SiteSettingsResponse,
    AutoNotificationConfigResponse,
    AutoNotificationConfigUpdate,
)
from app.schemas.response import Response, ResponseCode, BusinessError, success
from app.integrations.registry import IntegrationCapability, integration_registry
from app.core.model_endpoint_policy import (
    MODEL_ENDPOINT_ALLOWLIST_SETTING,
    ModelEndpointPolicyError,
    normalize_model_endpoint_allowlist,
)
from app.core.network_security import (
    SSRF_ALLOWED_TARGETS_SETTING,
    normalize_ssrf_allowlist,
)
from app.core.sandbox_network_policy import (
    SANDBOX_NETWORK_ALLOWLIST_SETTING,
    SandboxNetworkPolicyError,
    normalize_sandbox_network_allowlist,
)
from app.llm.capabilities import get_effective_input_capabilities
from app.llm.types import ContentType
from app.services.audit_log import AuditLogService
from app.tasks.audit_log import archive_old_audit_logs

router = APIRouter()

THEME_COLOR_SETTING_KEYS = {
    key
    for key in DEFAULT_SETTINGS
    if key.startswith("theme_") and key.endswith("_color")
}
MEMORY_EXTRACTION_MIN_COOLDOWN_SECONDS = 10
MEMORY_EXTRACTION_MAX_COOLDOWN_SECONDS = 3600
MEMORY_EXTRACTION_MIN_PENDING_TURNS = 1
MEMORY_EXTRACTION_MAX_PENDING_TURNS = 50
KB_IMAGE_UNDERSTANDING_INTEGER_BOUNDS = {
    "kb_image_understanding_max_images": (1, 20),
    "kb_image_understanding_max_image_bytes": (1, 50 * 1024 * 1024),
    "kb_image_understanding_max_image_pixels": (1, 40_000_000),
    "kb_image_understanding_concurrency": (1, 8),
}


def _setting_stored_str(value: Any, value_type: str) -> Optional[str]:
    """将设置值转为 set_value 的存储字符串形式（与 set_value 规则一致）。"""
    if value_type == "bool":
        return "true" if value else "false"
    if value_type == "json":
        return json.dumps(value) if value is not None else None
    return str(value) if value is not None else None


SENSITIVE_SETTING_KEYS = {
    "object_storage_access_key",
    "object_storage_secret_key",
}


INTEGRATION_SETTING_PREFIXES = ("sso_", "smtp_", "email_from_", "webhook_", "feishu_")

PRIVATE_INTERNAL_SETTING_KEYS = {"integration_permission_migration_completed"}


def _is_integration_setting(key: str) -> bool:
    return key in PRIVATE_INTERNAL_SETTING_KEYS or key.startswith(
        INTEGRATION_SETTING_PREFIXES
    )


def _reject_integration_setting(key: str) -> None:
    if _is_integration_setting(key):
        raise BusinessError(
            code=ResponseCode.NOT_FOUND, msg_key="setting_not_found", key=key
        )


async def _validate_setting_value(
    key: str, value: object, pending_settings: dict[str, Any] | None = None
) -> None:
    """Validate site setting values.

    Args:
        key: Setting key name
        value: Setting value to validate

    Raises:
        BusinessError: If validation fails
    """

    def raise_validation_error() -> NoReturn:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
        )

    if key in RESTRICTION_SWITCH_KEYS:
        if not isinstance(value, bool):
            raise_validation_error()
        return

    if key in {"icp_record_url", "terms_url", "privacy_url"}:
        if value in (None, ""):
            return
        if not isinstance(value, str):
            raise_validation_error()
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise_validation_error()
        return

    if key == "auth_page_layout":
        if not isinstance(value, str) or value not in {"centered", "split"}:
            raise_validation_error()
        return

    if key == "theme_mode":
        if not isinstance(value, str) or value not in {"system", "light", "dark"}:
            raise_validation_error()
        return

    if key == "theme_branding_display":
        if not isinstance(value, str) or value not in {
            "full",
            "name_only",
            "icon_only",
            "hidden",
        }:
            raise_validation_error()
        return

    if key == "watermark_enabled":
        if not isinstance(value, bool):
            raise_validation_error()
        return

    if key == "watermark_content":
        if not isinstance(value, str):
            raise_validation_error()
        # Reject padding instead of trimming: the value stored and audited is the value
        # validated, so a padded string cannot slip past the length limit.
        if not value or value != value.strip():
            raise_validation_error()
        if len(value) > WATERMARK_CONTENT_MAX_LENGTH:
            raise_validation_error()
        return

    watermark_bounds = WATERMARK_INTEGER_BOUNDS.get(key)
    if watermark_bounds:
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not watermark_bounds[0] <= value <= watermark_bounds[1]
        ):
            raise_validation_error()
        return

    if key in THEME_COLOR_SETTING_KEYS or key == "watermark_color":
        if value == "":
            return
        if not isinstance(value, str):
            raise_validation_error()
        color = value.strip()
        if color != value:
            raise_validation_error()
        if len(color) not in {4, 5, 7, 9} or not color.startswith("#"):
            raise_validation_error()
        if not all(char in "0123456789abcdefABCDEF" for char in color[1:]):
            raise_validation_error()
        return
    if key == MODEL_ENDPOINT_ALLOWLIST_SETTING:
        try:
            normalized_allowlist = normalize_model_endpoint_allowlist(value)
        except ModelEndpointPolicyError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key=exc.msg_key,
            ) from exc
        cast(list, value)[:] = normalized_allowlist
        return
    if key == SSRF_ALLOWED_TARGETS_SETTING:
        try:
            normalized_allowlist = normalize_ssrf_allowlist(value)
        except BusinessError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key=exc.msg_key,
            ) from exc
        cast(list, value)[:] = normalized_allowlist
        return

    if key == SANDBOX_NETWORK_ALLOWLIST_SETTING:
        try:
            normalized_allowlist = normalize_sandbox_network_allowlist(value)
        except SandboxNetworkPolicyError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="sandbox_network_allowlist_invalid",
            ) from exc
        cast(list, value)[:] = normalized_allowlist
        return
    if key == "default_team_role":
        if not isinstance(value, str) or value not in {"viewer", "member", "admin"}:
            raise_validation_error()
        return

    if key == "default_team_id":
        if value in (None, ""):
            return
        if not isinstance(value, str):
            raise_validation_error()
        try:
            team_id = UUID(value)
        except ValueError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
            ) from exc
        if not await Team.filter(id=team_id, is_deleted=False).exists():
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
            )
        return

    if key == "upload_storage_backend":
        if not isinstance(value, str) or value.lower() not in {"local", "object", "s3"}:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
            )
        return

    if key in {
        "object_storage_endpoint",
        "object_storage_bucket",
        "object_storage_region",
        "object_storage_access_key",
        "object_storage_secret_key",
    }:
        if not isinstance(value, str):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
            )
        return

    if key in {"object_storage_force_path_style", "object_storage_secure"}:
        if not isinstance(value, bool):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
            )
        return

    if key == "document_history_retention_days":
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < 30
            or value > 3650
        ):
            raise_validation_error()
        return

    if key == "document_history_archive_enabled":
        if not isinstance(value, bool):
            raise_validation_error()
        return

    if key == "memory_async_extraction_enabled":
        if not isinstance(value, bool):
            raise_validation_error()
        return

    if key == "memory_extraction_model_id":
        if not isinstance(value, str):
            raise_validation_error()
        return

    if key == "memory_extraction_cooldown_seconds":
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < MEMORY_EXTRACTION_MIN_COOLDOWN_SECONDS
            or value > MEMORY_EXTRACTION_MAX_COOLDOWN_SECONDS
        ):
            raise_validation_error()
        return

    if key == "memory_extraction_max_pending_turns":
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < MEMORY_EXTRACTION_MIN_PENDING_TURNS
            or value > MEMORY_EXTRACTION_MAX_PENDING_TURNS
        ):
            raise_validation_error()
    if key in {
        "bot_triggers_enabled",
        "bot_trigger_scripts_enabled",
        "bot_trigger_script_allow_network",
    }:
        if not isinstance(value, bool):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"errors": {key: "Must be a boolean"}},
            )
        return
    if key in BOT_TRIGGER_INTEGER_BOUNDS:
        minimum, maximum = BOT_TRIGGER_INTEGER_BOUNDS[key]
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < minimum
            or value > maximum
        ):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "errors": {
                        key: f"Must be an integer between {minimum} and {maximum}"
                    }
                },
            )
        if key in {
            "bot_trigger_min_interval_seconds",
            "bot_trigger_default_interval_seconds",
        }:
            effective_min = (
                value
                if key == "bot_trigger_min_interval_seconds"
                else (
                    pending_settings.get("bot_trigger_min_interval_seconds")
                    if pending_settings is not None
                    and "bot_trigger_min_interval_seconds" in pending_settings
                    else await SiteSetting.get_value(
                        "bot_trigger_min_interval_seconds", 900
                    )
                )
            )
            effective_default = (
                value
                if key == "bot_trigger_default_interval_seconds"
                else (
                    pending_settings.get("bot_trigger_default_interval_seconds")
                    if pending_settings is not None
                    and "bot_trigger_default_interval_seconds" in pending_settings
                    else await SiteSetting.get_value(
                        "bot_trigger_default_interval_seconds", 1800
                    )
                )
            )
            if (
                isinstance(effective_min, int)
                and not isinstance(effective_min, bool)
                and isinstance(effective_default, int)
                and not isinstance(effective_default, bool)
                and effective_default < effective_min
            ):
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    data={
                        "errors": {
                            key: (
                                "bot_trigger_default_interval_seconds must be "
                                ">= bot_trigger_min_interval_seconds"
                            )
                        }
                    },
                )
        return
    if key in {
        "kb_image_understanding_enabled",
        "kb_image_understanding_allow_external",
    }:
        if not isinstance(value, bool):
            raise_validation_error()
        if key == "kb_image_understanding_enabled" and value:
            configured_model_id = (
                pending_settings.get("kb_image_understanding_model_id")
                if pending_settings is not None
                and "kb_image_understanding_model_id" in pending_settings
                else await SiteSetting.get_value("kb_image_understanding_model_id", "")
            )
            if not configured_model_id:
                configured_ocr_id = (
                    pending_settings.get("kb_image_ocr_model_id")
                    if pending_settings is not None
                    and "kb_image_ocr_model_id" in pending_settings
                    else await SiteSetting.get_value("kb_image_ocr_model_id", "")
                )
                if not configured_ocr_id:
                    raise_validation_error()
                await _validate_setting_value(
                    "kb_image_ocr_model_id", configured_ocr_id, pending_settings
                )
            else:
                await _validate_setting_value(
                    "kb_image_understanding_model_id",
                    configured_model_id,
                    pending_settings,
                )
                configured_ocr_id = (
                    pending_settings.get("kb_image_ocr_model_id")
                    if pending_settings is not None
                    and "kb_image_ocr_model_id" in pending_settings
                    else await SiteSetting.get_value("kb_image_ocr_model_id", "")
                )
                if configured_ocr_id:
                    await _validate_setting_value(
                        "kb_image_ocr_model_id", configured_ocr_id, pending_settings
                    )
        return
    if key == "kb_image_understanding_model_id":
        if not isinstance(value, str):
            raise_validation_error()
        if value == "":
            enabled = (
                pending_settings.get("kb_image_understanding_enabled")
                if pending_settings is not None
                and "kb_image_understanding_enabled" in pending_settings
                else await SiteSetting.get_value(
                    "kb_image_understanding_enabled", False
                )
            )
            if enabled:
                configured_ocr_id = (
                    pending_settings.get("kb_image_ocr_model_id")
                    if pending_settings is not None
                    and "kb_image_ocr_model_id" in pending_settings
                    else await SiteSetting.get_value("kb_image_ocr_model_id", "")
                )
                if not configured_ocr_id:
                    raise_validation_error()
            return
        try:
            model_id = UUID(value)
        except ValueError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR, msg_key="validation_error"
            ) from exc
        model = await Model.filter(id=model_id).first()
        if (
            not model
            or not model.is_enabled
            or model.model_type != "chat"
            or ContentType.IMAGE
            not in get_effective_input_capabilities(model).modalities
        ):
            raise_validation_error()
        return

    if key == "kb_image_ocr_model_id":
        if not isinstance(value, str):
            raise_validation_error()
        if value == "":
            enabled = (
                pending_settings.get("kb_image_understanding_enabled")
                if pending_settings is not None
                and "kb_image_understanding_enabled" in pending_settings
                else await SiteSetting.get_value(
                    "kb_image_understanding_enabled", False
                )
            )
            if enabled:
                configured_model_id = (
                    pending_settings.get("kb_image_understanding_model_id")
                    if pending_settings is not None
                    and "kb_image_understanding_model_id" in pending_settings
                    else await SiteSetting.get_value(
                        "kb_image_understanding_model_id", ""
                    )
                )
                if not configured_model_id:
                    raise_validation_error()
            return
        # Preserve the existing vision-chat model on upgrades, but only accept
        # dedicated OCR models for new selections.
        try:
            model_id = UUID(value)
        except ValueError:
            raise_validation_error()
        model = await Model.filter(id=model_id).first()
        if (
            not model
            or not model.is_enabled
            or ContentType.IMAGE
            not in get_effective_input_capabilities(model).modalities
        ):
            raise_validation_error()
        if model.model_type != "ocr" and (
            model.model_type != "chat" or value != await SiteSetting.get_value(key, "")
        ):
            raise_validation_error()
        return

    bounds = KB_IMAGE_UNDERSTANDING_INTEGER_BOUNDS.get(key)
    if bounds:
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not bounds[0] <= value <= bounds[1]
        ):
            raise_validation_error()
        return

    if key != "kb_document_max_upload_size_mb":
        return
    if not isinstance(value, int) or isinstance(value, bool):
        raise_validation_error()
    if (
        value < KB_DOCUMENT_MIN_MAX_UPLOAD_SIZE_MB
        or value > KB_DOCUMENT_MAX_MAX_UPLOAD_SIZE_MB
    ):
        raise_validation_error()


def _storage_defaults() -> dict[str, Any]:
    return {
        key: config["value"]
        for key, config in DEFAULT_SETTINGS.items()
        if config["category"] == "storage"
    }


async def _validate_storage_settings_update(settings: dict[str, Any]) -> None:
    if not any(
        key == "upload_storage_backend" or key.startswith("object_storage_")
        for key in settings
    ):
        return

    storage_settings = _storage_defaults()
    storage_settings.update(await SiteSetting.get_all_by_category(category="storage"))
    storage_settings.update(settings)

    backend = str(storage_settings.get("upload_storage_backend", "local")).lower()
    if backend not in {"object", "s3"}:
        return

    missing = [
        key
        for key in (
            "object_storage_endpoint",
            "object_storage_bucket",
            "object_storage_access_key",
            "object_storage_secret_key",
        )
        if not storage_settings.get(key)
    ]
    if missing:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
        )


@router.get("", response_model=Response[SiteSettingsResponse])
async def get_all_settings(
    category: Optional[str] = None,
    current_user: User = Depends(PermissionChecker("admin:settings:read")),
):
    settings = await SiteSetting.get_all_by_category(category=category)
    settings = {
        key: value
        for key, value in settings.items()
        if not _is_integration_setting(key)
    }
    return success(data=SiteSettingsResponse(settings=settings))


@router.get(
    "/auto-notifications", response_model=Response[AutoNotificationConfigResponse]
)
async def get_auto_notification_config(
    current_user: User = Depends(PermissionChecker("admin:settings:read")),
):
    config = await SiteSetting.get_value("auto_notification_config", {})
    return success(
        data=AutoNotificationConfigResponse(
            channels=config.get("channels", []),
            enabled_types=config.get("enabled_types", []),
        )
    )


@router.put(
    "/auto-notifications", response_model=Response[AutoNotificationConfigResponse]
)
async def update_auto_notification_config(
    request: Request,
    data: AutoNotificationConfigUpdate,
    current_user: User = Depends(PermissionChecker("admin:settings:update")),
):
    old_config = await SiteSetting.get_value("auto_notification_config", {})

    valid_types = {t.value for t in AutoNotificationType}
    for type_key in data.enabled_types:
        if type_key not in valid_types:
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="invalid_notification_type",
                type_key=type_key,
            )

    valid_channels = {
        definition.provider_type
        for definition in integration_registry.all()
        if IntegrationCapability.NOTIFICATION in definition.capabilities
    }
    invalid_channels = set(data.channels) - valid_channels
    if invalid_channels:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="invalid_notification_channels",
            channels=", ".join(sorted(invalid_channels)),
        )

    new_config = {
        "channels": data.channels,
        "enabled_types": data.enabled_types,
    }

    await SiteSetting.set_value(
        key="auto_notification_config",
        value=new_config,
        value_type="json",
        category="notification",
        description="Auto notification configuration",
        is_public=False,
    )

    await AuditLogService.log(
        user=current_user,
        action="update_auto_notification_config",
        resource_type="site_setting",
        resource_id=None,
        resource_name="auto_notification_config",
        operation="update",
        status="success",
        request=request,
        changes={
            "before": old_config,
            "after": new_config,
        },
    )

    return success(
        data=AutoNotificationConfigResponse(
            channels=new_config["channels"],
            enabled_types=new_config["enabled_types"],
        )
    )


@router.get("/{key}", response_model=Response[SiteSettingResponse])
async def get_setting(
    key: str,
    current_user: User = Depends(PermissionChecker("admin:settings:read")),
):
    _reject_integration_setting(key)
    setting = await SiteSetting.filter(key=key).first()
    if not setting:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="setting_not_found",
            key=key,
        )
    return success(
        data=SiteSettingResponse(
            key=setting.key,
            value=SiteSetting._convert_setting_value(
                setting.key, setting.value, setting.value_type
            ),
            value_type=setting.value_type,
            category=setting.category,
            description=setting.description,
            is_public=setting.is_public,
        )
    )


@router.put("/{key}", response_model=Response[SiteSettingResponse])
async def update_setting(
    request: Request,
    key: str,
    data: SiteSettingUpdate,
    current_user: User = Depends(PermissionChecker("admin:settings:update")),
):
    old_setting = await SiteSetting.filter(key=key).first()
    old_value = None
    if old_setting:
        old_value = SiteSetting._convert_value(
            old_setting.value, old_setting.value_type
        )

    _reject_integration_setting(key)
    await _validate_setting_value(key, data.value)
    await _validate_storage_settings_update({key: data.value})

    setting = await SiteSetting.filter(key=key).first()
    if not setting:
        if key in DEFAULT_SETTINGS:
            config = DEFAULT_SETTINGS[key]
            setting = await SiteSetting.set_value(
                key=key,
                value=data.value,
                value_type=config["type"],
                category=config["category"],
                description=config["desc"],
                is_public=config["public"],
            )
        else:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="setting_not_found",
                key=key,
            )
    else:
        setting = await SiteSetting.set_value(
            key=key,
            value=data.value,
            value_type=setting.value_type,
            category=setting.category,
            description=setting.description,
            is_public=setting.is_public,
        )

    audit_old_value = "***" if key in SENSITIVE_SETTING_KEYS else old_value
    audit_new_value = "***" if key in SENSITIVE_SETTING_KEYS else data.value
    await AuditLogService.log(
        user=current_user,
        action="update_site_setting",
        resource_type="site_setting",
        resource_id=None,
        resource_name=key,
        operation="update",
        status="success",
        request=request,
        changes={
            "before": {"value": audit_old_value},
            "after": {"value": audit_new_value},
        },
        metadata={"category": setting.category},
    )

    return success(
        data=SiteSettingResponse(
            key=setting.key,
            value=SiteSetting._convert_value(setting.value, setting.value_type),
            value_type=setting.value_type,
            category=setting.category,
            description=setting.description,
            is_public=setting.is_public,
        )
    )


@router.put("", response_model=Response[SiteSettingsResponse])
async def bulk_update_settings(
    request: Request,
    data: SiteSettingBulkUpdate,
    current_user: User = Depends(PermissionChecker("admin:settings:update")),
):
    for key in data.settings:
        _reject_integration_setting(key)
    for key, value in data.settings.items():
        await _validate_setting_value(key, value, data.settings)
    await _validate_storage_settings_update(data.settings)

    updated_keys = []
    before_values: dict[str, object] = {}
    after_values: dict[str, object] = {}
    for key, value in data.settings.items():
        setting = await SiteSetting.filter(key=key).first()
        if setting:
            value_type = setting.value_type
            old_value = SiteSetting._convert_value(setting.value, value_type)
            await SiteSetting.set_value(
                key=key,
                value=value,
                value_type=value_type,
                category=setting.category,
                description=setting.description,
                is_public=setting.is_public,
            )
        elif key in DEFAULT_SETTINGS:
            config = DEFAULT_SETTINGS[key]
            value_type = config["type"]
            old_value = None
            await SiteSetting.set_value(
                key=key,
                value=value,
                value_type=value_type,
                category=config["category"],
                description=config["desc"],
                is_public=config["public"],
            )
        else:
            continue
        updated_keys.append(key)
        new_value = SiteSetting._convert_value(
            _setting_stored_str(value, value_type), value_type
        )
        if old_value != new_value:
            before_values[key] = "***" if key in SENSITIVE_SETTING_KEYS else old_value
            after_values[key] = "***" if key in SENSITIVE_SETTING_KEYS else new_value

    changes = None
    if before_values or after_values:
        changes = {
            "before": {"values": before_values},
            "after": {"values": after_values},
        }

    await AuditLogService.log(
        user=current_user,
        action="bulk_update_site_settings",
        resource_type="site_setting",
        resource_id=None,
        resource_name="bulk_update",
        operation="update",
        status="success",
        request=request,
        changes=changes,
        metadata={
            "updated_keys": updated_keys,
            "count": len(updated_keys),
        },
    )

    settings = await SiteSetting.get_all_by_category()
    settings = {
        key: value
        for key, value in settings.items()
        if not _is_integration_setting(key)
    }
    return success(data=SiteSettingsResponse(settings=settings))


@router.post("/reset", response_model=Response[SiteSettingsResponse])
async def reset_settings(
    request: Request,
    category: Optional[str] = None,
    current_user: User = Depends(PermissionChecker("admin:settings:update")),
):
    reset_keys = []
    before_values: dict[str, object] = {}
    after_values: dict[str, object] = {}
    for key, config in DEFAULT_SETTINGS.items():
        if category and config["category"] != category:
            continue
        if _is_integration_setting(key):
            continue
        old_setting = await SiteSetting.filter(key=key).first()
        old_value = (
            SiteSetting._convert_value(old_setting.value, old_setting.value_type)
            if old_setting
            else None
        )
        # 与 set_value 的存储规则一致：先转成存储字符串，再转回规范值比较
        new_value = SiteSetting._convert_value(
            _setting_stored_str(config["value"], config["type"]), config["type"]
        )
        await SiteSetting.set_value(
            key=key,
            value=config["value"],
            value_type=config["type"],
            category=config["category"],
            description=config["desc"],
            is_public=config["public"],
        )
        reset_keys.append(key)
        if old_value != new_value:
            before_values[key] = "***" if key in SENSITIVE_SETTING_KEYS else old_value
            after_values[key] = "***" if key in SENSITIVE_SETTING_KEYS else new_value

    changes = None
    if before_values or after_values:
        changes = {
            "before": {"values": before_values},
            "after": {"values": after_values},
        }

    await AuditLogService.log(
        user=current_user,
        action="reset_site_settings",
        resource_type="site_setting",
        resource_id=None,
        resource_name="reset",
        operation="update",
        status="success",
        request=request,
        changes=changes,
        metadata={
            "category": category,
            "reset_keys": reset_keys,
            "count": len(reset_keys),
        },
    )

    settings = await SiteSetting.get_all_by_category(category=category)
    settings = {
        key: value
        for key, value in settings.items()
        if not _is_integration_setting(key)
    }
    return success(data=SiteSettingsResponse(settings=settings))


@router.post("/archive-audit-logs", response_model=Response[dict])
async def trigger_archive_audit_logs(
    request: Request,
    current_user: User = Depends(PermissionChecker("audit:export")),
):
    try:
        # Use Celery task to avoid blocking the server
        task = archive_old_audit_logs.delay()  # type: ignore[attr-defined]
        task_id = task.id
    except Exception:
        # Log error without exposing stack trace to user
        await AuditLogService.log(
            user=current_user,
            action="trigger_audit_log_archive",
            resource_type="system",
            resource_id=None,
            resource_name="audit_log_archive",
            operation="execute",
            status="failed",
            request=request,
        )
        raise BusinessError(
            code=ResponseCode.INTERNAL_ERROR,
            msg_key="archive_failed",
        )

    await AuditLogService.log(
        user=current_user,
        action="trigger_audit_log_archive",
        resource_type="system",
        resource_id=None,
        resource_name="audit_log_archive",
        operation="execute",
        status="pending",
        request=request,
        metadata={"task_id": task_id},
    )

    return success(
        data={"task_id": task_id, "status": "pending"},
        msg_key="archive_task_started",
    )


@router.get("/archive-audit-logs/{task_id}", response_model=Response[dict])
async def get_archive_task_status(
    task_id: str,
    current_user: User = Depends(PermissionChecker("audit:export")),
):
    """查询归档任务状态"""
    from celery.result import AsyncResult

    task = AsyncResult(task_id, app=archive_old_audit_logs.app)  # type: ignore[attr-defined]

    response_data = {
        "task_id": task_id,
        "status": task.state,
    }

    if task.state == "PENDING":
        response_data["message"] = "Task is waiting to be executed"
    elif task.state == "STARTED":
        response_data["message"] = "Task is running"
    elif task.state == "SUCCESS":
        response_data["result"] = task.result
        response_data["message"] = "Task completed successfully"
    elif task.state == "FAILURE":
        response_data["error"] = str(task.info)
        response_data["message"] = "Task failed"
    else:
        response_data["message"] = f"Task state: {task.state}"

    return success(data=response_data)
