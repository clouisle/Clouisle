# Notifications

This guide explains how to view and manage notifications and direct messages in Clouisle.

## Overview

The message center is a personal, user-scoped inbox at `/app/messages`. It is shared across all teams you belong to: there is no team switcher inside the message center, and the bell badge shows the total unread count across teams.

Notifications keep you informed about:

- **Teams**: Member added/removed, role changes, ownership transfer
- **Users**: Account activated/deactivated, pending approval, password reset
- **Knowledge bases**: Document indexed or failed
- **Workflows**: Run success or failure
- **Agents**: Published or unpublished
- **API keys**: Expiring or expired
- **Security**: Login anomaly, account locked, password changed
- **Password expiry**: Expiring, expired, forced change
- **Admin announcements**: Global notifications created by administrators

## Notification Types

### In-App Notifications

**Displayed in the application:**
- Bell icon in the navigation bar
- Badge shows the global unread count across all teams
- Persistent until marked as read

**Personal message center:**
- One **System Notifications** conversation per user receives platform announcements, security alerts, workflow results, document mentions, and approval cards.
- Message presentation is explicit: normal notifications (including admin-created ones) render as Markdown, while workflow pause approvals, tool approvals, and document mentions render as action cards. Workflow, knowledge-base, and admin notification link targets are not shown as jump buttons yet.
- Team-related notifications show the originating team name before the title (for example `[Research Team] New member joined`), including membership, models, agents, workflows, knowledge-base processing, tool approvals, and notices created by administrators.
- Team-context notifications are rendered as cards with an event icon, title, Markdown details, and a clickable team label; clicking the team switches the current team in the workspace. Approval and document-mention action cards keep their action buttons, and older team notifications upgrade to the card form when their payload carries team context.
- Direct conversations are personal: the same two users keep one direct conversation regardless of which team they currently share. Starting a direct chat, sending messages, and uploading attachments require sharing at least one active, non-deleted team. If you no longer share any team, message history and attachments stay readable but the composer is disabled.
- Contacts and message search cover all your teams; there is no team switcher inside the message center.
- Attachments in direct conversations are visible to both participants and are authorized by conversation participation.

> **Note:** Per-user notification preferences (email digests, per-type toggles, quiet hours, push notifications) are **not implemented**. Notification configuration is global and managed by administrators (see [Notification Preferences](../settings/notification-preferences.md)).

## Accessing Notifications

### Message Center

**Steps:**

1. Click the **bell icon** (🔔) in the navigation bar (or open `/app/messages`)
2. The standalone message center page opens with your System Notifications conversation and direct chats
3. Select a conversation to read its messages, or select **New Direct Message** to choose a contact from any team you share
4. Search conversations and chat history across all your teams

**Badge indicator:**
- The badge shows the total unread count across all conversations and teams
- Disappears when everything is read

### External Channels

Administrators can enable Email, Webhook, and Feishu delivery. Approval-related notifications (workflow pause/input, tool approval, document mention) are converted into Markdown content plus a channel-supported action button/link that opens the in-app surface; external channels do not submit approval decisions directly.

## Managing Notifications

### Reading Notifications

**Mark as read:**

1. Open the message center and select a conversation
2. Messages are marked as read as you view them
3. The badge count decreases

**Mark all as read:**

1. Open the conversation and mark it read
2. The unread state for those notifications is cleared
3. The badge updates

> **Note:** Dismissing/deleting individual notifications is an admin action (admin notifications page). Regular users mark notifications as read.

### Notification Filters

The notification list supports filtering and search:

| Filter | Description |
|--------|-------------|
| **Type** | Notification type (workflow, kb, security, etc.) |
| **Level** | low, medium, high |
| **Scope** | global, team, user |
| **Unread** | Show only unread notifications |
| **Search** | Search by title/content |

### Desktop Notifications

The browser asks for permission to show desktop notifications. If granted, clicking a desktop notification opens `/app/messages`.

## Notification Types Reference

Automatic notifications (with admin-controlled delivery channels):

| Type | When |
|------|------|
| `team.member_added` / `team.member_removed` | Team membership changes |
| `team.role_changed` / `team.ownership_transferred` | Role / ownership changes |
| `team.model_granted` / `team.model_revoked` | Team model access changes |
| `user.activated` / `user.deactivated` | Account status changes |
| `user.password_reset` | Administrator resets a password |
| `user.pending_approval` | New registration awaiting approval |
| `kb.doc_indexed` / `kb.doc_failed` | Knowledge base document processing results |
| `workflow.run_success` / `workflow.run_failed` | Workflow execution results |
| `agent.published` / `agent.unpublished` | Agent publish state changes |
| `apikey.expiring` / `apikey.expired` | API key lifecycle |
| `security.login_anomaly` | Login from a new location/device |
| `security.account_locked` | Account locked after failed attempts |
| `security.password_changed` | Password changed |
| `password.expiring` / `password.expired` / `password.force_change` | Password policy events |

Team-scoped notifications are delivered to that team's members when created, but in the personal message center they appear in the recipient's single System Notifications conversation.

## Best Practices

**✅ Do:**
- Mark notifications as read regularly
- Review security alerts immediately
- Use search to find past direct messages across all teams

**❌ Don't:**
- Ignore security alerts
- Let notifications accumulate

## Troubleshooting

### Not Receiving Notifications

**Problem**: No notifications appearing

**Solutions:**
1. Check that notifications exist (admin creates/auto-generates them)
2. Verify the notification scope includes you (global/team/user)
3. Refresh the page
4. Contact the administrator

### Cannot Send a Direct Message

**Problem**: The composer is disabled in a direct conversation

**Solutions:**
1. Confirm you and the other person still share at least one active team
2. Ask a team administrator to add both of you back to a shared team
3. You can still read history and download old attachments while read-only

### Desktop Notifications Not Working

**Problem**: Browser notifications don't appear

**Solutions:**
1. Check browser permissions
2. Enable notifications in browser settings
3. Check system notification settings
4. Verify Clouisle has permission

## Related Documentation

- [Notification Preferences](../settings/notification-preferences.md) - Notification configuration
- [Profile Settings](./profile-settings.md) - Account settings
- [Workflow History](../workflows/workflow-history.md) - Workflow notifications

## Getting Help

If you need assistance with notifications:

1. **Documentation**: Review this guide
2. **Support**: Contact your organization's support team
3. **Administrator**: Reach out to your Clouisle administrator

---

**Last Updated**: 2026-12-18
