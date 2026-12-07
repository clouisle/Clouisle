# Clouisle Documentation

Welcome to the user and operator documentation for Clouisle. For the extended Chinese product overview and translated navigation, see [README_zh-CN.md](README_zh-CN.md).

## Structure

### Getting started
- [Introduction](getting-started/introduction.md)
- [Quick Start](getting-started/quick-start.md)
- [Development Setup](getting-started/development.md)
- [Basic Concepts](getting-started/basic-concepts.md)

### User guide
- [Authentication: login and registration](user-guide/authentication/login-register.md)
- [Password management](user-guide/authentication/password-management.md)
- [Single sign-on](user-guide/authentication/sso-user-guide.md)
- [Profile settings](user-guide/profile/profile-settings.md)
- [Notifications](user-guide/profile/notifications.md)
- [Teams](user-guide/teams/joining-teams.md)
- [Team collaboration](user-guide/teams/team-collaboration.md)
- [Team roles](user-guide/teams/team-roles.md)
- [Knowledge bases](user-guide/knowledge-base/browsing-kb.md)
- [Upload documents](user-guide/knowledge-base/uploading-documents.md)
- [WeChat iLink](user-guide/knowledge-base/wechat-collection.md)
- [Manage documents](user-guide/knowledge-base/document-management.md)
- [Search knowledge bases](user-guide/knowledge-base/searching.md)
- [Document metadata](user-guide/knowledge-base/document-metadata.md)
- [Knowledge base settings](user-guide/knowledge-base/kb-settings.md)
- [Configure agents](user-guide/agents/agent-configuration.md)
- [Embed and share agents](user-guide/agents/embed-and-share.md)
- [Chat with agents](user-guide/chat/chatting-with-agents.md)
- [Conversation management](user-guide/chat/conversation-management.md)
- [Chat file uploads](user-guide/chat/file-uploads.md)
- [Workflow builder](user-guide/workflows/workflow-builder.md)
- [Workflow nodes](user-guide/workflows/workflow-nodes.md)
- [Run workflows](user-guide/workflows/running-workflows.md)
- [Workflow history](user-guide/workflows/workflow-history.md)
- [API key management](user-guide/api-keys/managing-api-keys.md)
- [API key scopes](user-guide/api-keys/api-key-scopes.md)
- [Skills and memories](user-guide/settings/skills-and-memories.md)
- [Notification preferences](user-guide/settings/notification-preferences.md)
- [Team settings](user-guide/settings/team-settings.md)

### Admin guide
- [User management](admin-guide/users/user-management.md)
- [Team management](admin-guide/teams/team-management.md)
- [Knowledge base management](admin-guide/knowledge-base/kb-management.md)
- [Agent management](admin-guide/agents/agent-management.md)
- [Workflow management](admin-guide/workflows/workflow-management.md)
- [Model management](admin-guide/models/model-management.md)
- [Tool management](admin-guide/tools/tool-management.md)
- [Tools reference](admin-guide/tools/TOOLS.md)
- [MCP connections and approvals](admin-guide/tools/mcp-connections-and-approvals.md)
- [Permissions](admin-guide/permissions/PERMISSIONS.md)
- [Permission management](admin-guide/permissions/permission-management.md)
- [System settings](admin-guide/settings/system-settings.md)
- [Integrations and SSO settings](admin-guide/settings/SSO.md)
- [Automatic notifications](admin-guide/settings/AUTO_NOTIFICATIONS.md)
- [Roles, security, and observability](admin-guide/settings/roles-security-observability.md)
- [Audit logs](admin-guide/audit-logs/audit-log-management.md)

### API reference
- [Overview](api-reference/overview.md)
- [Quick start](api-reference/quick-start.md)
- [Authentication](api-reference/authentication.md)
- [Response format](api-reference/response-format.md)
- [Error codes](api-reference/error-codes.md)
- [Error handling](api-reference/error-handling.md)
- [Pagination](api-reference/pagination.md)
- [Filtering](api-reference/filtering.md)
- [Rate limiting](api-reference/rate-limiting.md)
- [File uploads](api-reference/file-uploads.md)
- [SSE streaming](api-reference/sse-streaming.md)
- [WebSocket API](api-reference/websocket-api.md)
- [Webhooks](api-reference/webhooks.md)
- [Webhooks guide](api-reference/webhooks-guide.md)
- [Batch operations](api-reference/batch-operations.md)
- [Sorting](api-reference/sorting.md)
- [SDK examples](api-reference/sdk-examples.md)
- [API best practices](api-reference/api-best-practices.md)
- [Endpoint reference directory](api-reference/endpoints/)
- [Agents API](api-reference/endpoints/agents.md)
- [API Keys API](api-reference/endpoints/api-keys.md)
- [Auth API](api-reference/endpoints/auth.md)
- [Chat API](api-reference/endpoints/chat.md)
- [Colsland API: Todo and documents](api-reference/endpoints/colsland.md)
- [Conversation Statistics API](api-reference/endpoints/conversations.md)
- [Delivery Log API](api-reference/endpoints/deliveries.md)
- [Embed API](api-reference/endpoints/embed.md)
- [Knowledge Bases API](api-reference/endpoints/knowledge-bases.md)
- [Memories API](api-reference/endpoints/memories.md)
- [Models API](api-reference/endpoints/models.md)
- [Notifications API](api-reference/endpoints/notifications.md)
- [Packages API](api-reference/endpoints/packages.md)
- [Prompts API](api-reference/endpoints/prompts.md)
- [Settings API](api-reference/endpoints/settings.md)
- [Skills API](api-reference/endpoints/skills.md)
- [Feishu Agent Chat API](api-reference/endpoints/feishu-agent.md)
- [SSO and Integrations API](api-reference/endpoints/sso.md)
- [Team Models API](api-reference/endpoints/team-models.md)
- [Teams API](api-reference/endpoints/teams.md)
- [Tools API](api-reference/endpoints/tools.md)
- [TOTP API](api-reference/endpoints/totp.md)
- [Users API](api-reference/endpoints/users.md)
- [Workflow Versions API](api-reference/endpoints/workflow-versions.md)
- [Workflows API](api-reference/endpoints/workflows.md)

### Concepts
- [Architecture](concepts/architecture.md)
- [Multi-tenancy](concepts/multi-tenancy.md)
- [RAG explained](concepts/rag-explained.md)
- [Agent vs. workflow](concepts/agent-vs-workflow.md)
- [Code sandbox](concepts/code-sandbox.md)
- [Vector embeddings](concepts/vector-embeddings.md)

### Best practices
- [Prompt engineering](best-practices/prompt-engineering.md)
- [Knowledge base optimization](best-practices/kb-optimization.md)
- [Workflow patterns](best-practices/workflow-patterns.md)
- [Performance tuning](best-practices/performance-tuning.md)

### Deployment
- [Deployment guide](deployment/DEPLOYMENT.md)
- [Docker Compose](deployment/docker-compose.md)
- [Kubernetes](deployment/kubernetes.md)
- [Environment variables](deployment/environment-variables.md)
- [High availability](deployment/high-availability.md)
- [Scaling](deployment/scaling.md)
- [Production checklist](deployment/production-checklist.md)

### Operations
- [Backup and recovery](deployment/backup-recovery.md)
- [Backup and restore](operations/backup-restore.md)
- [Monitoring](operations/monitoring.md)
- [Upgrading](operations/upgrading.md)
- [Troubleshooting](deployment/troubleshooting.md)
- [Security checklist](operations/security-checklist.md)

### Testing
- [Agent UI automation](testing/agent-ui-automation.md)

### Release notes
- [Changelog](CHANGELOG.md)

## Related docs

- Top-level docs index: `../README.md`
- Internal developer docs: `../dev/README.md`
- Repository overview: `../../README.md`
