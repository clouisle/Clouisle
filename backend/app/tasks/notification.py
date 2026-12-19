"""
通知相关的异步任务
"""

import logging
from html import escape as html_escape
from urllib.parse import urljoin, urlsplit
from dataclasses import dataclass
from uuid import UUID

import markdown  # type: ignore[import-untyped]

from app.core.celery import celery_app
from app.core.i18n import t
from app.core.timezone import now_utc
from app.models.feishu_user import FeishuUser
from app.integrations.factory import (
    NotificationAction,
    NotificationMessage,
    get_notification_integration,
)
from app.models.notification import (
    Notification,
    NotificationScope,
    NotificationDelivery,
    NotificationChannel,
    NotificationDeliveryStatus,
)
from app.models.site_setting import SiteSetting
from app.models.integration import Integration
from app.models.user import User, TeamMember, Team
from app.services.integration_features import active_features
from app.services.notification_channel_adapter import adapt_notification_for_channel
from app.integrations.registry import IntegrationCapability

logger = logging.getLogger(__name__)

# Markdown 转换器
md = markdown.Markdown(extensions=["extra", "nl2br", "sane_lists"])


def _delivery_error_message() -> str:
    return "notification_delivery_failed"


@dataclass
class NotificationContext:
    """通知上下文，包含所有需要的数据，避免重复查询"""

    notification: Notification
    site_name: str
    team: Team | None = None
    user: User | None = None


async def _get_absolute_notification_url(link_url: str | None) -> str | None:
    """Resolve app-relative links against the current site URL."""
    if not link_url:
        return None
    parsed = urlsplit(link_url)
    if parsed.scheme or parsed.netloc:
        return link_url
    site_url = await SiteSetting.get_value("site_url", "")
    if not site_url:
        raise ValueError("site_url is not configured")
    return urljoin(f"{site_url.rstrip('/')}/", link_url.lstrip("/"))


async def _resolve_notification_link_url(link_url: str | None) -> str | None:
    """Absolute URL for external buttons; keep the original link if site URL is unset."""
    if not link_url:
        return None
    try:
        return await _get_absolute_notification_url(link_url)
    except ValueError:
        logger.warning(
            "site_url is not configured; keeping relative notification link %s",
            link_url,
        )
        return link_url


def _get_event_loop():
    """获取或创建事件循环"""
    import asyncio

    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        return loop
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


async def _load_notification_context(
    notification_id: UUID,
) -> NotificationContext | None:
    """
    一次性加载通知所需的所有上下文数据

    Args:
        notification_id: 通知ID

    Returns:
        NotificationContext 或 None（如果通知不存在）
    """
    notification = await Notification.filter(id=notification_id).first()
    if not notification:
        logger.error(f"Notification {notification_id} not found")
        return None

    site_name = await SiteSetting.get_value("site_name", "Clouisle")

    team = None
    user = None

    if notification.scope == NotificationScope.TEAM and notification.team_id:
        team = await Team.filter(id=notification.team_id).first()
    elif notification.scope == NotificationScope.USER and notification.user_id:
        user = await User.filter(id=notification.user_id).first()

    return NotificationContext(
        notification=notification,
        site_name=site_name,
        team=team,
        user=user,
    )


async def _get_feishu_recipients(notification: Notification) -> list[tuple[str, str]]:
    """Return active recipients as (Feishu user ID, locale) pairs."""
    if notification.scope == NotificationScope.GLOBAL:
        users = await User.filter(is_active=True).all()
    elif notification.scope == NotificationScope.TEAM and notification.team_id:
        members = await TeamMember.filter(
            team_id=notification.team_id
        ).prefetch_related("user")
        users = [member.user for member in members if member.user.is_active]
    elif notification.scope == NotificationScope.USER and notification.user_id:
        user = await User.filter(id=notification.user_id, is_active=True).first()
        users = [user] if user else []
    else:
        return []

    user_ids = list(dict.fromkeys(user.id for user in users))
    if not user_ids:
        return []
    bindings = await FeishuUser.filter(user_id__in=user_ids).all()
    binding_by_user_id = {
        str(binding.user_id): binding.feishu_user_id for binding in bindings
    }
    return [
        (binding_by_user_id[str(user.id)], getattr(user, "locale", "en") or "en")
        for user in users
        if str(user.id) in binding_by_user_id
    ]


async def _update_delivery_status(
    notification_id: UUID,
    channel: NotificationChannel,
    status: NotificationDeliveryStatus,
    error_message: str | None = None,
) -> None:
    """更新发送状态"""
    delivery = await NotificationDelivery.filter(
        notification_id=notification_id,
        channel=channel,
    ).first()

    if delivery:
        delivery.status = status
        if error_message:
            delivery.error_message = error_message
        if status == NotificationDeliveryStatus.FAILED:
            delivery.retry_count += 1
        if status == NotificationDeliveryStatus.SUCCESS:
            delivery.sent_at = now_utc()
        await delivery.save()


def _build_notification_message(
    ctx: NotificationContext,
    locale: str = "en",
) -> tuple[str, str]:
    """
    根据通知范围构建消息标题和内容

    Args:
        ctx: 通知上下文
        locale: 语言代码

    Returns:
        tuple[str, str]: (标题, 内容)
    """
    notification = ctx.notification
    site_name = ctx.site_name

    # 基础标题
    title = f"【{site_name}】{notification.title}"
    content = notification.content

    data = getattr(notification, "data", None)
    data_team_name = ""
    if isinstance(data, dict):
        raw_team_name = data.get("team_name")
        if isinstance(raw_team_name, str):
            data_team_name = raw_team_name.strip()

    # 根据 scope 添加上下文信息
    if notification.scope == NotificationScope.TEAM and ctx.team:
        team_label = t("email_team_prefix", lang=locale)
        title = f"【{site_name}】[{ctx.team.name}] {notification.title}"
        content = f"**{team_label}**: {ctx.team.name}\n\n{notification.content}"

    elif notification.scope == NotificationScope.USER and ctx.user:
        user_label = t("email_user_prefix", lang=locale)
        if (
            data_team_name
            and data_team_name not in title
            and data_team_name not in content
        ):
            team_label = t("email_team_prefix", lang=locale)
            title = (
                f"【{site_name}】[{data_team_name}] "
                f"[@{ctx.user.username}] {notification.title}"
            )
            content = (
                f"**{team_label}**: {data_team_name}\n\n"
                f"**{user_label}**: {ctx.user.username}\n\n{notification.content}"
            )
        else:
            title = f"【{site_name}】[@{ctx.user.username}] {notification.title}"
            content = f"**{user_label}**: {ctx.user.username}\n\n{notification.content}"

    return title, content


def _adapt_notification_message(
    ctx: NotificationContext,
    locale: str = "en",
    *,
    resolved_link_url: str | None = None,
):
    title, content = _build_notification_message(ctx, locale)
    return adapt_notification_for_channel(
        ctx.notification,
        title=title,
        content=content,
        locale=locale,
        resolved_link_url=resolved_link_url,
    )


async def _get_notification_recipients(
    notification: Notification,
) -> list[tuple[str, str]]:
    """
    根据通知范围获取收件人列表

    Args:
        notification: 通知对象

    Returns:
        收件人列表 [(email, locale), ...]
    """
    recipients: list[tuple[str, str]] = []

    if notification.scope == NotificationScope.GLOBAL:
        # 全局通知：发送给所有激活用户
        users = await User.filter(is_active=True, email__not="").all()
        recipients = [
            (user.email, getattr(user, "locale", "en")) for user in users if user.email
        ]

    elif notification.scope == NotificationScope.TEAM:
        # 团队通知：发送给团队所有成员
        if notification.team_id:
            members = await TeamMember.filter(
                team_id=notification.team_id
            ).prefetch_related("user")
            recipients = [
                (member.user.email, getattr(member.user, "locale", "en"))
                for member in members
                if member.user.is_active and member.user.email
            ]

    elif notification.scope == NotificationScope.USER:
        # 个人通知：发送给指定用户
        if notification.user_id:
            user = await User.filter(id=notification.user_id, is_active=True).first()
            if user and user.email:
                recipients = [(user.email, getattr(user, "locale", "en"))]

    return recipients


def _build_email_html(
    title: str,
    content_html: str,
    link_url: str | None,
    site_name: str,
    locale: str = "en",
    actions: tuple[NotificationAction, ...] = (),
) -> str:
    """构建邮件 HTML 内容"""
    view_details = t("email_view_details", lang=locale)
    footer = t("email_footer", lang=locale, site_name=site_name)

    body_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <style>
        .content h1, .content h2, .content h3 {{ color: #333; margin-top: 1em; margin-bottom: 0.5em; }}
        .content p {{ margin: 0.5em 0; }}
        .content ul, .content ol {{ padding-left: 1.5em; }}
        .content li {{ margin: 0.25em 0; }}
        .content code {{ background: #f4f4f4; padding: 2px 6px; border-radius: 3px; font-family: monospace; }}
        .content pre {{ background: #f4f4f4; padding: 12px; border-radius: 6px; overflow-x: auto; }}
        .content blockquote {{ border-left: 4px solid #ddd; margin: 1em 0; padding-left: 1em; color: #666; }}
        .content a {{ color: #0066ff; }}
        .content strong {{ font-weight: 600; }}
        .content em {{ font-style: italic; }}
    </style>
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: #f8f9fa; padding: 20px; border-radius: 8px; margin-bottom: 20px;">
        <h2 style="color: #333; margin: 0;">{title}</h2>
    </div>

    <div class="content" style="padding: 20px 0; color: #333; line-height: 1.6;">
        {content_html}
    </div>
"""

    if actions:
        buttons = "".join(
            (
                f'<a href="{html_escape(action.url, quote=True)}" '
                'style="display: inline-block; background: #0066ff; color: white; '
                "padding: 12px 32px; text-decoration: none; border-radius: 6px; "
                'margin: 0 6px;">'
                f"{html_escape(action.label)}</a>"
            )
            for action in actions
        )
        body_html += f"""
    <div style="text-align: center; margin: 30px 0;">
        {buttons}
    </div>
"""
    elif link_url:
        body_html += f"""
    <div style="text-align: center; margin: 30px 0;">
        <a href="{link_url}" style="display: inline-block; background: #0066ff; color: white; padding: 12px 32px; text-decoration: none; border-radius: 6px;">{view_details}</a>
    </div>
"""

    body_html += f"""
    <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
    <p style="color: #999; font-size: 12px; text-align: center;">
        {footer}
    </p>
</body>
</html>
"""
    return body_html


def _build_email_text(
    title: str,
    content: str,
    link_url: str | None,
    site_name: str,
    locale: str = "en",
    actions: tuple[NotificationAction, ...] = (),
) -> str:
    """构建邮件纯文本内容"""
    view_details = t("email_view_details", lang=locale)
    footer = t("email_footer", lang=locale, site_name=site_name)

    body_text = f"""{title}

{content}
"""
    if actions:
        for action in actions:
            body_text += f"\n{action.label}: {action.url}"
    elif link_url:
        body_text += f"\n{view_details}: {link_url}"

    body_text += f"\n\n---\n{footer}"
    return body_text


@celery_app.task(name="send_notification_email", bind=True, max_retries=3)
def send_notification_email_task(self, notification_id: str):
    """
    发送通知邮件的异步任务

    Args:
        notification_id: 通知ID
    """
    loop = _get_event_loop()
    try:
        loop.run_until_complete(_send_notification_email(UUID(notification_id)))
    except Exception as exc:
        # 更新状态为失败
        loop.run_until_complete(
            _update_delivery_status(
                UUID(notification_id),
                NotificationChannel.EMAIL,
                NotificationDeliveryStatus.FAILED,
                _delivery_error_message(),
            )
        )
        raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1))


async def _send_notification_email(notification_id: UUID):
    """
    发送通知邮件的实际逻辑
    """
    # 更新状态为发送中
    await _update_delivery_status(
        notification_id,
        NotificationChannel.EMAIL,
        NotificationDeliveryStatus.SENDING,
    )

    # 一次性加载所有上下文
    ctx = await _load_notification_context(notification_id)
    if not ctx:
        raise ValueError("notification_not_found")

    # 获取收件人（包含语言偏好）
    recipients = await _get_notification_recipients(ctx.notification)

    if not recipients:
        logger.warning(f"No recipients found for notification {notification_id}")
        await _update_delivery_status(
            notification_id,
            NotificationChannel.EMAIL,
            NotificationDeliveryStatus.SUCCESS,
        )
        return

    # 按语言分组收件人，减少重复构建邮件内容
    locale_groups: dict[str, list[str]] = {}
    for email, locale in recipients:
        if locale not in locale_groups:
            locale_groups[locale] = []
        locale_groups[locale].append(email)

    # 发送邮件
    success_count = 0
    failed_emails = []
    resolved_link_url = await _resolve_notification_link_url(ctx.notification.link_url)

    for locale, emails in locale_groups.items():
        # 为每种语言构建一次邮件内容
        adapted = _adapt_notification_message(
            ctx, locale, resolved_link_url=resolved_link_url
        )
        title, content = adapted.title, adapted.content
        subject = f"【{ctx.site_name}】{ctx.notification.title}"

        # 将 Markdown 转换为 HTML
        md.reset()
        content_html = md.convert(content)

        body_text = _build_email_text(
            title,
            content,
            adapted.link_url,
            ctx.site_name,
            locale,
            actions=adapted.actions,
        )
        body_html = _build_email_html(
            ctx.notification.title,
            content_html,
            adapted.link_url,
            ctx.site_name,
            locale,
            actions=adapted.actions,
        )

        # 发送给该语言组的所有收件人
        for email in emails:
            try:
                result = await get_notification_integration(
                    NotificationChannel.EMAIL
                ).send(
                    NotificationMessage(
                        title=subject,
                        content=body_text,
                        recipient=email,
                        html_content=body_html,
                        actions=adapted.actions,
                    )
                )
                if result:
                    success_count += 1
                else:
                    failed_emails.append(email)
            except Exception as e:
                logger.error(f"Failed to send notification email to {email}: {e}")
                failed_emails.append(email)

    logger.info(
        f"Sent notification email to {success_count}/{len(recipients)} recipients"
    )

    # 更新发送状态
    if success_count == len(recipients):
        await _update_delivery_status(
            notification_id,
            NotificationChannel.EMAIL,
            NotificationDeliveryStatus.SUCCESS,
        )
    elif success_count > 0:
        # 部分成功
        await _update_delivery_status(
            notification_id,
            NotificationChannel.EMAIL,
            NotificationDeliveryStatus.SUCCESS,
            t(
                "notification_delivery_partial_success",
                success_count=success_count,
                total_count=len(recipients),
            ),
        )
    else:
        raise RuntimeError("email_send_failed")


@celery_app.task(name="send_notification_webhook", bind=True, max_retries=3)
def send_notification_webhook_task(self, notification_id: str):
    """
    发送通用 Webhook 通知的异步任务

    Args:
        notification_id: 通知ID
    """
    loop = _get_event_loop()
    try:
        loop.run_until_complete(_send_notification_webhook(UUID(notification_id)))
    except Exception as exc:
        loop.run_until_complete(
            _update_delivery_status(
                UUID(notification_id),
                NotificationChannel.WEBHOOK,
                NotificationDeliveryStatus.FAILED,
                _delivery_error_message(),
            )
        )
        raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1))


async def _send_notification_webhook(notification_id: UUID) -> bool:
    """
    发送通用 Webhook 通知的实际逻辑
    """
    await _update_delivery_status(
        notification_id,
        NotificationChannel.WEBHOOK,
        NotificationDeliveryStatus.SENDING,
    )

    ctx = await _load_notification_context(notification_id)
    if not ctx:
        raise ValueError("notification_not_found")

    # Webhook 使用英文（通用）
    resolved_link_url = await _resolve_notification_link_url(ctx.notification.link_url)
    adapted = _adapt_notification_message(
        ctx, "en", resolved_link_url=resolved_link_url
    )

    result = await get_notification_integration(NotificationChannel.WEBHOOK).send(
        NotificationMessage(
            title=adapted.title,
            content=adapted.content,
            link_url=adapted.link_url,
            link_label=adapted.link_label,
            actions=adapted.actions,
        )
    )

    if result:
        logger.info(f"Webhook notification sent successfully for {notification_id}")
        await _update_delivery_status(
            notification_id,
            NotificationChannel.WEBHOOK,
            NotificationDeliveryStatus.SUCCESS,
        )
        return True
    else:
        raise RuntimeError("webhook_send_failed")


@celery_app.task(name="send_notification_feishu", bind=True, max_retries=3)
def send_notification_feishu_task(self, notification_id: str):
    loop = _get_event_loop()
    try:
        loop.run_until_complete(_send_notification_feishu(UUID(notification_id)))
    except Exception as exc:
        loop.run_until_complete(
            _update_delivery_status(
                UUID(notification_id),
                NotificationChannel.FEISHU,
                NotificationDeliveryStatus.FAILED,
                _delivery_error_message(),
            )
        )
        raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1))


async def _send_notification_feishu(notification_id: UUID) -> bool:
    await _update_delivery_status(
        notification_id,
        NotificationChannel.FEISHU,
        NotificationDeliveryStatus.SENDING,
    )
    ctx = await _load_notification_context(notification_id)
    if not ctx:
        raise ValueError("notification_not_found")

    integration = await Integration.get_or_none(provider_type="feishu")
    if IntegrationCapability.NOTIFICATION.value not in active_features(integration):
        raise ValueError("feishu_notification_not_enabled")

    recipients = await _get_feishu_recipients(ctx.notification)
    if not recipients:
        await _update_delivery_status(
            notification_id,
            NotificationChannel.FEISHU,
            NotificationDeliveryStatus.SKIPPED,
            "feishu_no_bound_recipients",
        )
        return True

    handler = get_notification_integration(NotificationChannel.FEISHU)
    successes = 0
    failures = 0
    for feishu_user_id, locale in recipients:
        try:
            resolved_link_url = await _resolve_notification_link_url(
                ctx.notification.link_url
            )
            adapted = _adapt_notification_message(
                ctx, locale, resolved_link_url=resolved_link_url
            )
            await handler.send(
                NotificationMessage(
                    title=adapted.title,
                    content=adapted.content,
                    link_url=adapted.link_url,
                    link_label=adapted.link_label
                    or t("email_view_details", lang=locale),
                    recipient=feishu_user_id,
                    actions=adapted.actions,
                )
            )
            successes += 1
        except Exception:
            failures += 1
            logger.exception(
                "Feishu notification failed for recipient %s", feishu_user_id
            )

    if successes == 0:
        raise RuntimeError("feishu_send_failed")

    error_message = None
    if failures:
        error_message = t(
            "notification_delivery_partial_success",
            success_count=successes,
            total_count=len(recipients),
        )
    await _update_delivery_status(
        notification_id,
        NotificationChannel.FEISHU,
        NotificationDeliveryStatus.SUCCESS,
        error_message,
    )
    return True
