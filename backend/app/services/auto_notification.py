"""
自动通知服务 - 统一处理系统自动通知的发送
"""

import logging
from typing import Optional
from uuid import UUID

from app.core.timezone import now_utc
from app.integrations.factory import (
    get_notification_integration,
    dispatch_notification_task,
)
from app.models.site_setting import SiteSetting
from app.models.notification import (
    AutoNotificationType,
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
    NotificationLevel,
    NotificationScope,
    NotificationSource,
)
from app.services.notification import create_notification

logger = logging.getLogger(__name__)


async def enrich_team_context(
    data: Optional[dict],
    team_id: UUID | None,
) -> Optional[dict]:
    """Attach originating team id/name so notifications can identify their team."""
    if team_id is None:
        return data
    from app.models.user import Team

    enriched = dict(data) if isinstance(data, dict) else {}
    enriched.setdefault("team_id", str(team_id))
    if enriched.get("team_name"):
        return enriched
    try:
        team = await Team.filter(id=team_id).first()
    except Exception as exc:
        logger.warning("Failed to load team %s for notification: %s", team_id, exc)
        return enriched
    if team and team.name:
        enriched["team_name"] = team.name
    return enriched


class AutoNotificationService:
    """自动通知服务"""

    @classmethod
    async def get_config(cls) -> dict:
        """获取自动通知配置"""
        config = await SiteSetting.get_value("auto_notification_config", {})
        return config or {}

    @classmethod
    async def is_enabled(cls, notification_type: AutoNotificationType) -> bool:
        """检查指定通知类型是否启用"""
        config = await cls.get_config()
        enabled_types = config.get("enabled_types", [])
        return notification_type.value in enabled_types

    @classmethod
    async def get_channels(cls) -> list[NotificationChannel]:
        """获取全局配置的外部渠道"""
        config = await cls.get_config()
        channels = []
        for name in config.get("channels", []):
            try:
                integration = get_notification_integration(name)
            except ValueError:
                logger.warning(f"Unknown notification channel: {name}")
                continue
            channels.append(integration.id)
        return channels

    @classmethod
    async def _is_channel_enabled(cls, channel: NotificationChannel) -> bool:
        try:
            integration = get_notification_integration(channel)
        except ValueError:
            return False
        return await integration.is_enabled()

    @classmethod
    async def send(
        cls,
        notification_type: AutoNotificationType,
        scope: NotificationScope,
        title: str,
        content: str,
        user_id: Optional[UUID] = None,
        team_id: Optional[UUID] = None,
        data: Optional[dict] = None,
        link_url: Optional[str] = None,
        level: NotificationLevel = NotificationLevel.MEDIUM,
        required_in_app: bool = False,
        in_app_only: bool = False,
        notification_id: UUID | None = None,
    ) -> Optional[Notification]:
        """
        发送自动通知

        Args:
            notification_type: 自动通知类型
            scope: 通知范围 (global/team/user)
            title: 通知标题
            content: 通知内容 (支持 Markdown)
            user_id: 目标用户ID (scope=user 时必填)
            team_id: 目标团队ID (scope=team 时必填)
            data: 附加数据
            link_url: 相关链接
            level: 通知级别
            required_in_app: 即使类型被禁用，仍投递必须处理的站内消息

        Returns:
            创建的通知对象，如果通知类型未启用则返回 None
        """
        # 检查通知类型是否启用
        enabled = await cls.is_enabled(notification_type)
        if not enabled and not required_in_app:
            logger.debug(
                f"Auto notification type {notification_type.value} is disabled, skipping"
            )
            return None

        if team_id is not None:
            data = await enrich_team_context(data, team_id)

        # 创建站内通知
        fields = dict(
            scope=scope,
            team_id=team_id,
            user_id=user_id,
            type=notification_type.value,
            source=NotificationSource.SYSTEM,
            title=title,
            content=content,
            level=level,
            data=data,
            link_url=link_url,
            created_at=now_utc(),
            updated_at=now_utc(),
        )
        if notification_id is None:
            notification = await Notification.create(**fields)
            created = True
        else:
            notification, created = await Notification.get_or_create(
                id=notification_id, defaults=fields
            )

        if created:
            await create_notification(notification)

        logger.info(
            f"Created auto notification: type={notification_type.value}, "
            f"scope={scope.value}, id={notification.id}"
        )
        # 桥接至 IM 消息流（系统通知会话）
        try:
            from app.services.im_system_bridge import bridge_notification_to_im

            await bridge_notification_to_im(notification)
        except Exception as exc:
            logger.warning(
                "Failed to bridge notification %s to IM: %s", notification.id, exc
            )

        # 获取配置的外部渠道并触发发送
        if created and enabled and not in_app_only:
            channels = await cls.get_channels()
            if channels:
                await cls._trigger_external_channels(notification, channels)

        return notification

    @classmethod
    async def _trigger_external_channels(
        cls,
        notification: Notification,
        channels: list[NotificationChannel],
    ) -> None:
        """触发外部渠道发送"""

        for channel in channels:
            if not await cls._is_channel_enabled(channel):
                logger.debug(
                    f"Channel {channel.value} is not enabled, skipping for notification {notification.id}"
                )
                continue

            delivery = await NotificationDelivery.create(
                notification_id=notification.id,
                channel=channel,
                status=NotificationDeliveryStatus.PENDING,
                created_at=now_utc(),
                updated_at=now_utc(),
            )
            try:
                result = dispatch_notification_task(channel, str(notification.id))
                delivery.task_id = result.id
                await delivery.save()
                logger.info(
                    f"Triggered {channel.value} notification task for {notification.id}, task_id={result.id}"
                )
            except Exception as error:
                logger.error(
                    f"Failed to trigger {channel.value} notification task: {error}"
                )
                delivery.status = NotificationDeliveryStatus.FAILED
                delivery.error_message = "task_dispatch_failed"
                await delivery.save()

    @classmethod
    async def send_to_user(
        cls,
        notification_type: AutoNotificationType,
        user_id: UUID,
        title: str,
        content: str,
        data: Optional[dict] = None,
        link_url: Optional[str] = None,
        level: NotificationLevel = NotificationLevel.MEDIUM,
        required_in_app: bool = False,
        in_app_only: bool = False,
        notification_id: UUID | None = None,
        team_id: UUID | None = None,
    ) -> Optional[Notification]:
        """发送用户级别的自动通知（便捷方法）"""
        return await cls.send(
            notification_type=notification_type,
            scope=NotificationScope.USER,
            user_id=user_id,
            team_id=team_id,
            title=title,
            content=content,
            data=data,
            link_url=link_url,
            level=level,
            required_in_app=required_in_app,
            in_app_only=in_app_only,
            notification_id=notification_id,
        )

    @classmethod
    async def send_to_team(
        cls,
        notification_type: AutoNotificationType,
        team_id: UUID,
        title: str,
        content: str,
        data: Optional[dict] = None,
        link_url: Optional[str] = None,
        level: NotificationLevel = NotificationLevel.MEDIUM,
    ) -> Optional[Notification]:
        """发送团队级别的自动通知（便捷方法）"""
        return await cls.send(
            notification_type=notification_type,
            scope=NotificationScope.TEAM,
            team_id=team_id,
            title=title,
            content=content,
            data=data,
            link_url=link_url,
            level=level,
        )

    @classmethod
    async def send_global(
        cls,
        notification_type: AutoNotificationType,
        title: str,
        content: str,
        data: Optional[dict] = None,
        link_url: Optional[str] = None,
        level: NotificationLevel = NotificationLevel.MEDIUM,
    ) -> Optional[Notification]:
        """发送全局自动通知（便捷方法）"""
        return await cls.send(
            notification_type=notification_type,
            scope=NotificationScope.GLOBAL,
            title=title,
            content=content,
            data=data,
            link_url=link_url,
            level=level,
        )
