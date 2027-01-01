import * as React from 'react'
import { Navigate, type RouteObject } from 'react-router-dom'

import RootRoute from '@/app/root-route'
import AuthLayout from '@/app/(auth)/layout'
import PlatformLayout from '@/app/(platform)/layout'
import DashboardLayout from '@/app/(dashboard)/layout'
import SiteSettingsLayout from '@/app/(dashboard)/site-settings/layout'
import ChatLayout from '@/app/(chat)/layout'
import EmbedLayout from '@/app/(embed)/layout'
import NotFound from '@/app/not-found'
import { RouteErrorFallback } from '@/components/route-error-fallback'
import { FullPageLoader } from '@/components/full-page-loader'
import ColslandLayout from '@/app/colsland/layout'
import {
  ColslandHomeLoading,
  ColslandTodoLoading,
  ColslandWorkspaceLoading,
} from '@/app/colsland/_components/route-loading'

const LoginPage = React.lazy(() => import('@/app/(auth)/login/page'))
const RegisterPage = React.lazy(() => import('@/app/(auth)/register/page'))
const ForgotPasswordPage = React.lazy(() => import('@/app/(auth)/forgot-password/page'))
const ResetPasswordPage = React.lazy(() => import('@/app/(auth)/reset-password/page'))
const ChangePasswordPage = React.lazy(() => import('@/app/(auth)/change-password/page'))
const TotpSetupPage = React.lazy(() => import('@/app/(auth)/totp-setup/page'))
const VerifyPage = React.lazy(() => import('@/app/(auth)/verify/page'))
const SsoCallbackPage = React.lazy(() => import('@/app/(auth)/sso-callback/page'))
const SsoLinkCallbackPage = React.lazy(() => import('@/app/(auth)/sso-link-callback/page'))

const PlatformHomePage = React.lazy(() => import('@/app/(platform)/app/page'))
const PlatformCapabilitiesPage = React.lazy(() => import('@/app/(platform)/app/capabilities/page'))
const PlatformCapabilitiesCodePage = React.lazy(() => import('@/app/(platform)/app/capabilities/code/page'))
const PlatformSkillDetailPage = React.lazy(() => import('@/app/(platform)/app/capabilities/skills/[id]/page'))
const PlatformModelsPage = React.lazy(() => import('@/app/(platform)/app/models/page'))
const PlatformAppsPage = React.lazy(() => import('@/app/(platform)/app/apps/page'))
const AgentConfigPage = React.lazy(() => import('@/app/(platform)/app/apps/[id]/page'))
const AgentLogsPage = React.lazy(() => import('@/app/(platform)/app/apps/[id]/logs/page'))
const AgentMonitorPage = React.lazy(() => import('@/app/(platform)/app/apps/[id]/monitor/page'))
const AgentApiPage = React.lazy(() => import('@/app/(platform)/app/apps/[id]/api/page'))
const WorkflowEditorPage = React.lazy(() => import('@/app/(platform)/app/apps/workflow/[id]/page'))
const WorkflowLogsPage = React.lazy(() => import('@/app/(platform)/app/apps/workflow/[id]/logs/page'))
const WorkflowMonitorPage = React.lazy(() => import('@/app/(platform)/app/apps/workflow/[id]/monitor/page'))
const WorkflowApiPage = React.lazy(() => import('@/app/(platform)/app/apps/workflow/[id]/api/page'))
const PlatformTeamPage = React.lazy(() => import('@/app/(platform)/app/team/page'))
const PlatformKbPage = React.lazy(() => import('@/app/(platform)/app/kb/page'))
const PlatformKbDetailPage = React.lazy(() => import('@/app/(platform)/app/kb/[id]/page'))
const PlatformKbSearchPage = React.lazy(() => import('@/app/(platform)/app/kb/[id]/search/page'))
const PlatformKbApiPage = React.lazy(() => import('@/app/(platform)/app/kb/[id]/api/page'))
const PlatformKbDocumentsPreviewPage = React.lazy(() => import('@/app/(platform)/app/kb/[id]/documents/preview/page'))
const PlatformKbDocumentPage = React.lazy(() => import('@/app/(platform)/app/kb/[id]/documents/[docId]/page'))
const PlatformApiKeysPage = React.lazy(() => import('@/app/(platform)/app/api-keys/page'))
const PlatformMemoriesPage = React.lazy(() => import('@/app/(platform)/app/memories/page'))
const PlatformMessagesPage = React.lazy(() => import('@/app/(platform)/app/messages/page'))

const DashboardHomePage = React.lazy(() => import('@/app/(dashboard)/dashboard/page'))
const ObservabilityPage = React.lazy(() => import('@/app/(dashboard)/dashboard/observability/page'))
const ObservabilityRunDetailPage = React.lazy(() => import('@/app/(dashboard)/dashboard/observability/runs/[source]/[runId]/page'))
const ActivitiesPage = React.lazy(() => import('@/app/(dashboard)/activities/page'))
const AdminApiKeysPage = React.lazy(() => import('@/app/(dashboard)/api-keys/page'))
const AdminAppsPage = React.lazy(() => import('@/app/(dashboard)/apps/page'))
const AdminAgentEditPage = React.lazy(() => import('@/app/(dashboard)/apps/agents/[id]/edit/page'))
const AdminWorkflowEditPage = React.lazy(() => import('@/app/(dashboard)/apps/workflows/[id]/edit/page'))
const AuditLogsPage = React.lazy(() => import('@/app/(dashboard)/audit-logs/page'))
const AdminCapabilitiesPage = React.lazy(() => import('@/app/(dashboard)/capabilities/page'))
const AdminCapabilitiesCodePage = React.lazy(() => import('@/app/(dashboard)/capabilities/code/page'))
const AdminSkillDetailPage = React.lazy(() => import('@/app/(dashboard)/capabilities/skills/[id]/page'))
const DeliveriesPage = React.lazy(() => import('@/app/(dashboard)/deliveries/page'))
const KnowledgeBasesPage = React.lazy(() => import('@/app/(dashboard)/knowledge-bases/page'))
const KnowledgeBaseDetailPage = React.lazy(() => import('@/app/(dashboard)/knowledge-bases/[id]/page'))
const KnowledgeBaseSearchPage = React.lazy(() => import('@/app/(dashboard)/knowledge-bases/[id]/search/page'))
const KnowledgeBaseApiPage = React.lazy(() => import('@/app/(dashboard)/knowledge-bases/[id]/api/page'))
const KnowledgeBaseDocumentsPreviewPage = React.lazy(() => import('@/app/(dashboard)/knowledge-bases/[id]/documents/preview/page'))
const KnowledgeBaseDocumentPage = React.lazy(() => import('@/app/(dashboard)/knowledge-bases/[id]/documents/[docId]/page'))
const MemoriesPage = React.lazy(() => import('@/app/(dashboard)/memories/page'))
const ModelsPage = React.lazy(() => import('@/app/(dashboard)/models/page'))
const AdminNotificationsPage = React.lazy(() => import('@/app/(dashboard)/notifications/page'))
const PermissionsPage = React.lazy(() => import('@/app/(dashboard)/permissions/page'))
const RolesPage = React.lazy(() => import('@/app/(dashboard)/roles/page'))
const TeamsPage = React.lazy(() => import('@/app/(dashboard)/teams/page'))
const UsersPage = React.lazy(() => import('@/app/(dashboard)/users/page'))
const SiteSettingsPage = React.lazy(() => import('@/app/(dashboard)/site-settings/page'))
const SiteSettingsSecurityPage = React.lazy(() => import('@/app/(dashboard)/site-settings/security/page'))
const SiteSettingsStoragePage = React.lazy(() => import('@/app/(dashboard)/site-settings/storage/page'))
const SiteSettingsParsingPage = React.lazy(() => import('@/app/(dashboard)/site-settings/parsing/page'))
const SiteSettingsIntegrationsPage = React.lazy(() => import('@/app/(dashboard)/site-settings/integrations/page'))
const SiteSettingsEmailIntegrationPage = React.lazy(() => import('@/app/(dashboard)/site-settings/integrations/email/page'))
const SiteSettingsWebhookIntegrationPage = React.lazy(() => import('@/app/(dashboard)/site-settings/integrations/webhook/page'))
const SiteSettingsWechatIntegrationPage = React.lazy(() => import('@/app/(dashboard)/site-settings/integrations/wechat/page'))
const SiteSettingsFeishuIntegrationPage = React.lazy(() => import('@/app/(dashboard)/site-settings/integrations/feishu/page'))
const SiteSettingsWatermarkPage = React.lazy(() => import('@/app/(dashboard)/site-settings/watermark/page'))
const SiteSettingsNotificationsPage = React.lazy(() => import('@/app/(dashboard)/site-settings/notifications/page'))
const SiteSettingsMemoryPage = React.lazy(() => import('@/app/(dashboard)/site-settings/memory/page'))
const SiteSettingsBotPage = React.lazy(() => import('@/app/(dashboard)/site-settings/bot/page'))

const PublicChatPage = React.lazy(() => import('@/app/(chat)/chat/[id]/page'))
const UnifiedRunPage = React.lazy(() => import('@/app/(chat)/run/[id]/page'))

const EmbedAgentPage = React.lazy(() => import('@/app/(embed)/embed/agent/[id]/page'))
const EmbedWorkflowPage = React.lazy(() => import('@/app/(embed)/embed/workflow/[id]/page'))

const ColslandPage = React.lazy(() => import('@/app/colsland/page'))
const ColslandBotPage = React.lazy(() => import('@/app/colsland/bot/page'))
const ColslandTodoPage = React.lazy(() => import('@/app/colsland/todo/page'))
const ColslandProjectLayout = React.lazy(
  () => import('@/app/colsland/projects/[projectId]/layout'),
)
const ColslandProjectPage = React.lazy(
  () => import('@/app/colsland/projects/[projectId]/page'),
)
const ColslandProjectDocumentPage = React.lazy(
  () => import('@/app/colsland/projects/[projectId]/documents/[documentId]/page'),
)
const ColslandProjectFilePage = React.lazy(
  () => import('@/app/colsland/projects/[projectId]/files/[assetId]/page'),
)
const ColslandProjectFolderPage = React.lazy(
  () => import('@/app/colsland/projects/[projectId]/folders/[folderId]/page'),
)

/**
 * Route definitions only. `createBrowserRouter` lives in `app/router.tsx` so
 * tests can import this module without touching `document`.
 */
function withCaseSensitive(route: RouteObject): RouteObject {
  const { children, ...rest } = route
  if (children) {
    return {
      ...rest,
      index: false,
      caseSensitive: true,
      children: children.map(withCaseSensitive),
    }
  }
  return { ...rest, caseSensitive: true }
}

const routeConfig = [
  {
    element: <RootRoute />,
    errorElement: <RouteErrorFallback />,
    children: [
      { path: '/', element: <Navigate to="/app" replace /> },
      {
        element: <AuthLayout />,
        children: [
          { path: 'login', element: <LoginPage /> },
          { path: 'register', element: <RegisterPage /> },
          { path: 'forgot-password', element: <ForgotPasswordPage /> },
          { path: 'reset-password', element: <ResetPasswordPage /> },
          { path: 'change-password', element: <ChangePasswordPage /> },
          { path: 'totp-setup', element: <TotpSetupPage /> },
          { path: 'verify', element: <VerifyPage /> },
          { path: 'sso-callback', element: <SsoCallbackPage /> },
          { path: 'sso-link-callback', element: <SsoLinkCallbackPage /> },
        ],
      },
      {
        element: <PlatformLayout />,
        children: [
          { path: 'app', element: <PlatformHomePage /> },
          { path: 'app/capabilities', element: <PlatformCapabilitiesPage /> },
          { path: 'app/capabilities/code', element: <PlatformCapabilitiesCodePage /> },
          { path: 'app/capabilities/skills/:id', element: <PlatformSkillDetailPage /> },
          { path: 'app/models', element: <PlatformModelsPage /> },
          { path: 'app/apps', element: <PlatformAppsPage /> },
          { path: 'app/apps/:id', element: <AgentConfigPage /> },
          { path: 'app/apps/:id/logs', element: <AgentLogsPage /> },
          { path: 'app/apps/:id/monitor', element: <AgentMonitorPage /> },
          { path: 'app/apps/:id/api', element: <AgentApiPage /> },
          { path: 'app/apps/workflow/:id', element: <WorkflowEditorPage /> },
          { path: 'app/apps/workflow/:id/logs', element: <WorkflowLogsPage /> },
          { path: 'app/apps/workflow/:id/monitor', element: <WorkflowMonitorPage /> },
          { path: 'app/apps/workflow/:id/api', element: <WorkflowApiPage /> },
          { path: 'app/team', element: <PlatformTeamPage /> },
          { path: 'app/kb', element: <PlatformKbPage /> },
          { path: 'app/kb/:id', element: <PlatformKbDetailPage /> },
          { path: 'app/kb/:id/search', element: <PlatformKbSearchPage /> },
          { path: 'app/kb/:id/api', element: <PlatformKbApiPage /> },
          { path: 'app/kb/:id/documents/preview', element: <PlatformKbDocumentsPreviewPage /> },
          { path: 'app/kb/:id/documents/:docId', element: <PlatformKbDocumentPage /> },
          { path: 'app/api-keys', element: <PlatformApiKeysPage /> },
          { path: 'app/memories', element: <PlatformMemoriesPage /> },
          { path: 'app/messages', element: <PlatformMessagesPage /> },
        ],
      },
      {
        element: <DashboardLayout />,
        children: [
          { path: 'dashboard', element: <DashboardHomePage /> },
          { path: 'dashboard/observability', element: <ObservabilityPage /> },
          { path: 'dashboard/observability/runs/:source/:runId', element: <ObservabilityRunDetailPage /> },
          { path: 'activities', element: <ActivitiesPage /> },
          { path: 'api-keys', element: <AdminApiKeysPage /> },
          { path: 'apps', element: <AdminAppsPage /> },
          { path: 'apps/agents/:id/edit', element: <AdminAgentEditPage /> },
          { path: 'apps/workflows/:id/edit', element: <AdminWorkflowEditPage /> },
          { path: 'audit-logs', element: <AuditLogsPage /> },
          { path: 'capabilities', element: <AdminCapabilitiesPage /> },
          { path: 'capabilities/code', element: <AdminCapabilitiesCodePage /> },
          { path: 'capabilities/skills/:id', element: <AdminSkillDetailPage /> },
          { path: 'deliveries', element: <DeliveriesPage /> },
          { path: 'knowledge-bases', element: <KnowledgeBasesPage /> },
          { path: 'knowledge-bases/:id', element: <KnowledgeBaseDetailPage /> },
          { path: 'knowledge-bases/:id/search', element: <KnowledgeBaseSearchPage /> },
          { path: 'knowledge-bases/:id/api', element: <KnowledgeBaseApiPage /> },
          { path: 'knowledge-bases/:id/documents/preview', element: <KnowledgeBaseDocumentsPreviewPage /> },
          { path: 'knowledge-bases/:id/documents/:docId', element: <KnowledgeBaseDocumentPage /> },
          { path: 'memories', element: <MemoriesPage /> },
          { path: 'models', element: <ModelsPage /> },
          { path: 'notifications', element: <AdminNotificationsPage /> },
          { path: 'permissions', element: <PermissionsPage /> },
          { path: 'roles', element: <RolesPage /> },
          { path: 'teams', element: <TeamsPage /> },
          { path: 'users', element: <UsersPage /> },
          {
            path: 'site-settings',
            element: <SiteSettingsLayout />,
            children: [
              { index: true, element: <SiteSettingsPage /> },
              { path: 'security', element: <SiteSettingsSecurityPage /> },
              { path: 'storage', element: <SiteSettingsStoragePage /> },
              { path: 'parsing', element: <SiteSettingsParsingPage /> },
              { path: 'integrations', element: <SiteSettingsIntegrationsPage /> },
              { path: 'integrations/email', element: <SiteSettingsEmailIntegrationPage /> },
              { path: 'integrations/webhook', element: <SiteSettingsWebhookIntegrationPage /> },
              { path: 'integrations/wechat', element: <SiteSettingsWechatIntegrationPage /> },
              { path: 'integrations/feishu', element: <SiteSettingsFeishuIntegrationPage /> },
              { path: 'watermark', element: <SiteSettingsWatermarkPage /> },
              { path: 'notifications', element: <SiteSettingsNotificationsPage /> },
              { path: 'memory', element: <SiteSettingsMemoryPage /> },
              { path: 'bot', element: <SiteSettingsBotPage /> },
            ],
          },
        ],
      },
      {
        element: <ChatLayout />,
        children: [
          { path: 'chat/:id', element: <PublicChatPage /> },
          { path: 'run/:id', element: <UnifiedRunPage /> },
        ],
      },
      {
        element: <EmbedLayout />,
        children: [
          { path: 'embed/agent/:id', element: <EmbedAgentPage /> },
          { path: 'embed/workflow/:id', element: <EmbedWorkflowPage /> },
        ],
      },
      {
        element: <ColslandLayout />,
        children: [
          {
            path: 'colsland',
            element: (
              <React.Suspense fallback={<ColslandHomeLoading />}>
                <ColslandPage />
              </React.Suspense>
            ),
          },
          {
            path: 'colsland/bot',
            element: (
              <React.Suspense fallback={<FullPageLoader />}>
                <ColslandBotPage />
              </React.Suspense>
            ),
          },
          {
            path: 'colsland/todo',
            element: (
              <React.Suspense fallback={<ColslandTodoLoading />}>
                <ColslandTodoPage />
              </React.Suspense>
            ),
          },
          {
            element: (
              <React.Suspense fallback={<ColslandWorkspaceLoading />}>
                <ColslandProjectLayout />
              </React.Suspense>
            ),
            children: [
              { path: 'colsland/projects/:projectId', element: <ColslandProjectPage /> },
              {
                path: 'colsland/projects/:projectId/documents/:documentId',
                element: <ColslandProjectDocumentPage />,
              },
              {
                path: 'colsland/projects/:projectId/files/:assetId',
                element: <ColslandProjectFilePage />,
              },
              {
                path: 'colsland/projects/:projectId/folders/:folderId',
                element: <ColslandProjectFolderPage />,
              },
            ],
          },
        ],
      },
      { path: '*', element: <NotFound /> },
    ],
  },
]

// The previous Next.js router matched paths case-sensitively.
export const routes = routeConfig.map(withCaseSensitive)
