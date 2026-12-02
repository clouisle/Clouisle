import { defaultLocale, locales, type Locale } from './config'

import enCommon from './en/common.json'
import enNav from './en/nav.json'
import enAuth from './en/auth.json'
import enDashboard from './en/dashboard.json'
import enTeams from './en/teams.json'
import enUsers from './en/users.json'
import enRoles from './en/roles.json'
import enPermissions from './en/permissions.json'
import enSettings from './en/settings.json'
import enSiteSettings from './en/siteSettings.json'
import enErrors from './en/errors.json'
import enModels from './en/models.json'
import enPlatform from './en/platform.json'
import enAgents from './en/agents.json'
import enApps from './en/apps.json'
import enChat from './en/chat.json'
import enKnowledgeBases from './en/knowledgeBases.json'
import enTools from './en/tools.json'
import enConversations from './en/conversations.json'
import enApiKeys from './en/apiKeys.json'
import enPublicChat from './en/publicChat.json'
import enPromptGenerator from './en/promptGenerator.json'
import enWorkflow from './en/workflow.json'
import enActivities from './en/activities.json'
import enAuditLogs from './en/auditLogs.json'
import enSso from './en/sso.json'
import enNotifications from './en/notifications.json'
import enRun from './en/run.json'
import enMemories from './en/memories.json'
import enEmbed from './en/embed.json'
import enPackages from './en/packages.json'
import enOnboarding from './en/onboarding.json'
import enDeliveryLog from './en/deliveryLog.json'
import enApprovals from './en/approvals.json'

import zhCommon from './zh/common.json'
import zhNav from './zh/nav.json'
import zhAuth from './zh/auth.json'
import zhDashboard from './zh/dashboard.json'
import zhTeams from './zh/teams.json'
import zhUsers from './zh/users.json'
import zhRoles from './zh/roles.json'
import zhPermissions from './zh/permissions.json'
import zhSettings from './zh/settings.json'
import zhSiteSettings from './zh/siteSettings.json'
import zhErrors from './zh/errors.json'
import zhModels from './zh/models.json'
import zhPlatform from './zh/platform.json'
import zhAgents from './zh/agents.json'
import zhApps from './zh/apps.json'
import zhChat from './zh/chat.json'
import zhKnowledgeBases from './zh/knowledgeBases.json'
import zhTools from './zh/tools.json'
import zhConversations from './zh/conversations.json'
import zhApiKeys from './zh/apiKeys.json'
import zhPublicChat from './zh/publicChat.json'
import zhPromptGenerator from './zh/promptGenerator.json'
import zhWorkflow from './zh/workflow.json'
import zhActivities from './zh/activities.json'
import zhAuditLogs from './zh/auditLogs.json'
import zhSso from './zh/sso.json'
import zhNotifications from './zh/notifications.json'
import zhRun from './zh/run.json'
import zhMemories from './zh/memories.json'
import zhEmbed from './zh/embed.json'
import zhPackages from './zh/packages.json'
import zhOnboarding from './zh/onboarding.json'
import zhDeliveryLog from './zh/deliveryLog.json'
import zhApprovals from './zh/approvals.json'

// Static imports keep every catalog in the bundle, matching the previous
// request-time loader and letting the build validate that each JSON exists.
const MESSAGE_MODULES: Record<Locale, Record<string, unknown>[]> = {
  en: [
    enCommon, enNav, enAuth, enDashboard, enTeams, enUsers, enRoles,
    enPermissions, enSettings, enSiteSettings, enErrors, enModels,
    enPlatform, enAgents, enApps, enChat, enKnowledgeBases, enTools,
    enConversations, enApiKeys, enPublicChat, enPromptGenerator, enWorkflow,
    enActivities, enAuditLogs, enSso, enNotifications, enRun, enMemories,
    enEmbed, enPackages, enOnboarding, enDeliveryLog, enApprovals,
  ],
  zh: [
    zhCommon, zhNav, zhAuth, zhDashboard, zhTeams, zhUsers, zhRoles,
    zhPermissions, zhSettings, zhSiteSettings, zhErrors, zhModels,
    zhPlatform, zhAgents, zhApps, zhChat, zhKnowledgeBases, zhTools,
    zhConversations, zhApiKeys, zhPublicChat, zhPromptGenerator, zhWorkflow,
    zhActivities, zhAuditLogs, zhSso, zhNotifications, zhRun, zhMemories,
    zhEmbed, zhPackages, zhOnboarding, zhDeliveryLog, zhApprovals,
  ],
}

export type Messages = Record<string, unknown>

export function loadMessages(locale: Locale): Messages {
  const messages: Messages = {}
  for (const moduleMessages of MESSAGE_MODULES[locale]) {
    Object.assign(messages, moduleMessages)
  }
  return messages
}

export function isLocale(value: unknown): value is Locale {
  return typeof value === 'string' && (locales as readonly string[]).includes(value)
}

export function resolveInitialLocale(): Locale {
  if (typeof document !== 'undefined') {
    const cookieLocale = document.cookie
      .split('; ')
      .find((row) => row.startsWith('locale='))
      ?.split('=')[1]
    if (isLocale(cookieLocale)) return cookieLocale
  }

  if (typeof navigator !== 'undefined' && navigator.language) {
    const browserLocale = navigator.language.split('-')[0]
    if (isLocale(browserLocale)) return browserLocale
  }

  return defaultLocale
}
