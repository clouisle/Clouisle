"""Generated legacy compatibility translations from Babel catalogs."""

TRANSLATIONS: dict[str, dict[str, str]] = {
    "access_denied": {"en": "Access denied", "zh": "访问被拒绝"},
    "account_deleted": {"en": "Account deleted successfully", "zh": "账号已删除"},
    "account_deletion_disabled": {
        "en": "Account deletion is disabled by administrator",
        "zh": "管理员已禁用账号自主删除功能",
    },
    "account_locked": {
        "en": "Account is locked. Please try again later.",
        "zh": "账户已被锁定，请稍后再试。",
    },
    "account_locked_after_attempts": {
        "en": "Too many failed login attempts. Account has been locked.",
        "zh": "登录失败次数过多，账户已被锁定。",
    },
    "active_alert_not_found": {"en": "Active alert not found", "zh": "活动告警未找到"},
    "agent_access_denied": {
        "en": "You don't have access to this agent",
        "zh": "您无权访问此智能体",
    },
    "agent_attachments_disabled": {
        "en": "This agent does not accept attachments.",
        "zh": "此智能体未启用附件。",
    },
    "agent_context_required": {
        "en": "Agent context is required",
        "zh": "需要智能体上下文",
    },
    "agent_context_required_for_knowledge_search": {
        "en": "Agent context required for knowledge_search",
        "zh": "knowledge_search 需要 Agent 上下文",
    },
    "agent_context_required_for_mcp_tool": {
        "en": "Agent context required for MCP tool",
        "zh": "MCP 工具需要 Agent 上下文",
    },
    "agent_context_required_for_skill": {
        "en": "Agent context is required for skill execution",
        "zh": "执行技能需要智能体上下文",
    },
    "agent_created": {"en": "Agent created successfully", "zh": "智能体创建成功"},
    "agent_deleted": {"en": "Agent deleted successfully", "zh": "智能体删除成功"},
    "agent_duplicated": {"en": "Agent duplicated successfully", "zh": "智能体复制成功"},
    "agent_model_unavailable": {
        "en": "Configured agent model is unavailable",
        "zh": "配置的智能体模型不可用",
    },
    "agent_name_exists": {
        "en": "Agent with this name already exists",
        "zh": "该智能体名称已存在",
    },
    "agent_not_found": {"en": "Agent not found", "zh": "智能体未找到"},
    "agent_not_published": {"en": "Agent is not published", "zh": "智能体未发布"},
    "agent_published": {"en": "Agent published successfully", "zh": "智能体发布成功"},
    "agent_run_auth_error": {
        "en": "The AI model service could not be authenticated right now. Please contact your administrator to check the model configuration.",
        "zh": "当前 AI 模型服务鉴权失败，暂时无法回复。请联系管理员检查模型配置。",
    },
    "agent_run_connection_error": {
        "en": "Sorry, I couldn't reach the AI service right now. Please try again in a moment.",
        "zh": "抱歉，当前连接 AI 服务出现异常，暂时无法完成回复。请稍后重试。",
    },
    "agent_run_content_filter": {
        "en": "Sorry, this request or response triggered safety filters. Please adjust your prompt and try again.",
        "zh": "抱歉，本次请求或生成内容触发了安全策略限制，请调整内容后重试。",
    },
    "agent_run_context_lost": {
        "en": "Sorry, this conversation or agent is no longer available. Please start a new conversation.",
        "zh": "抱歉，当前对话或智能体已不可用，请开启新的对话重试。",
    },
    "agent_run_enqueue_failed": {
        "en": "Sorry, the request could not be queued right now. Please try again in a moment.",
        "zh": "抱歉，当前任务暂时无法排队执行，请稍后重试。",
    },
    "agent_run_lock_busy": {
        "en": "Another reply is already in progress for this conversation. Please wait a moment and try again.",
        "zh": "当前对话已有正在处理的回复，请稍候再试。",
    },
    "agent_run_model_unavailable": {
        "en": "Sorry, the configured AI model is currently unavailable. Please contact your administrator.",
        "zh": "抱歉，当前智能体关联的模型暂不可用，请联系管理员检查模型配置。",
    },
    "agent_run_not_found": {"en": "Agent run not found", "zh": "智能体运行记录未找到"},
    "agent_run_quota_error": {
        "en": "Sorry, the available model quota has been exceeded. Please contact your administrator.",
        "zh": "抱歉，当前可用模型配额不足，暂时无法继续回复，请联系管理员处理。",
    },
    "agent_run_rate_limit_error": {
        "en": "The AI service is currently busy due to rate limits. Please wait a moment and try again.",
        "zh": "当前请求较为集中，AI 服务暂时限流，请稍等片刻后重试。",
    },
    "agent_run_service_unavailable": {
        "en": "Sorry, the agent encountered a temporary issue and couldn't complete this response. Please try again later.",
        "zh": "抱歉，智能体服务暂时遇到异常，无法完成本次回复，请稍后重试。",
    },
    "agent_run_task_crashed": {
        "en": "Sorry, the agent run ended unexpectedly. Please try again in a moment.",
        "zh": "抱歉，智能体运行意外中断，请稍后重试。",
    },
    "agent_run_timeout_error": {
        "en": "Sorry, the response timed out while the service was busy. Please try again or simplify your request.",
        "zh": "抱歉，本次回复生成超时，服务当前较忙，请稍后重试或简化请求。",
    },
    "agent_run_worker_lost": {
        "en": "Sorry, the execution worker was interrupted before finishing. Please try regenerating.",
        "zh": "抱歉，后台执行节点在完成前意外中断，请尝试重新生成。",
    },
    "agent_tool_access_denied": {
        "en": "You cannot access the Agent's tool ‘{tool_name}’. Ask its owner or team administrator for access.",
        "zh": "你无权使用 Agent 的工具“{tool_name}”。请联系工具所有者或团队管理员开通权限。",
    },
    "agent_tool_connection_access_denied": {
        "en": "You cannot use the connection configured for tool ‘{tool_name}’. Ask the Agent owner to review its connection settings.",
        "zh": "你无权使用工具“{tool_name}”配置的连接。请联系 Agent 所有者检查连接设置。",
    },
    "agent_tool_connection_default_required": {
        "en": "Tool ‘{tool_name}’ has multiple personal connections. Set a default in its connection settings and try again.",
        "zh": "工具“{tool_name}”有多个个人连接。请在该工具的连接设置中设定默认连接后重试。",
    },
    "agent_tool_connection_inactive": {
        "en": "Tool ‘{tool_name}’ needs its connection reauthorized. Open its connection settings and sign in again.",
        "zh": "工具“{tool_name}”的连接需要重新授权。请在该工具的连接设置中重新登录。",
    },
    "agent_tool_connection_required": {
        "en": "Tool ‘{tool_name}’ needs a connection. Open its connection settings, add your account or sign in, then try again.",
        "zh": "工具“{tool_name}”需要连接。请在该工具的连接设置中添加账号或登录后重试。",
    },
    "agent_unpublished": {
        "en": "Agent unpublished successfully",
        "zh": "智能体已取消发布",
    },
    "agent_updated": {"en": "Agent updated successfully", "zh": "智能体更新成功"},
    "alert_rule_not_found": {"en": "Alert rule not found", "zh": "告警规则未找到"},
    "all_chunks_failed_to_embed": {
        "en": "All chunks failed to embed: {error}",
        "zh": "所有分块嵌入失败：{error}",
    },
    "all_files_failed": {"en": "All files failed to parse", "zh": "所有文件解析失败"},
    "already_exists": {"en": "Resource already exists", "zh": "资源已存在"},
    "already_team_member": {
        "en": "User is already a member of this team",
        "zh": "用户已是该团队成员",
    },
    "answer_must_be_string": {
        "en": "Answer must be a non-empty string for {question_id}",
        "zh": "{question_id} 的回答必须为非空字符串",
    },
    "answer_required_for_question": {
        "en": "Answer required for {question_id}",
        "zh": "{question_id} 的回答为必填项",
    },
    "answers_must_be_object": {
        "en": "Answers must be an object",
        "zh": "回答内容必须是对象",
    },
    "answers_unknown_question_id": {
        "en": "Answers contain an unknown question id",
        "zh": "回答包含未知的问题 ID",
    },
    "api_key_activated": {
        "en": "API key activated successfully",
        "zh": "API 密钥已激活",
    },
    "api_key_already_active": {
        "en": "API key is already active",
        "zh": "API 密钥已经是激活状态",
    },
    "api_key_already_inactive": {
        "en": "API key is already inactive",
        "zh": "API 密钥已经是禁用状态",
    },
    "api_key_authentication_failed": {
        "en": "API key authentication failed",
        "zh": "API 密钥认证失败",
    },
    "api_key_created": {"en": "API key created successfully", "zh": "API 密钥创建成功"},
    "api_key_deactivated": {
        "en": "API key deactivated successfully",
        "zh": "API 密钥已禁用",
    },
    "api_key_deleted": {"en": "API key deleted successfully", "zh": "API 密钥删除成功"},
    "api_key_expired": {"en": "API key has expired", "zh": "API 密钥已过期"},
    "api_key_knowledge_base_restriction_empty": {
        "en": "This API key's knowledge bases are no longer available. Bind a knowledge base before using it.",
        "zh": "该 API 密钥绑定的知识库已不可用，请先绑定知识库再使用。",
    },
    "api_key_no_agent_access": {
        "en": "This API key does not have access to the requested Agent",
        "zh": "此 API 密钥无权访问请求的 Agent",
    },
    "api_key_no_knowledge_base_access": {
        "en": "This API key cannot access the requested knowledge base.",
        "zh": "该 API 密钥无权访问所请求的知识库。",
    },
    "api_key_no_workflow_access": {
        "en": "This API key does not have access to the requested Workflow",
        "zh": "此 API 密钥无权访问请求的工作流",
    },
    "api_key_not_found": {"en": "API key not found", "zh": "API 密钥未找到"},
    "api_key_rate_limit_unavailable": {
        "en": "Rate limiting is temporarily unavailable. Please retry later.",
        "zh": "速率限制服务暂时不可用，请稍后重试。",
    },
    "api_key_required": {
        "en": "API key is required for webhook calls",
        "zh": "Webhook 调用需要 API 密钥",
    },
    "api_key_updated": {"en": "API key updated successfully", "zh": "API 密钥更新成功"},
    "approval_policy_invalid": {
        "en": "The approval policy is invalid",
        "zh": "审批策略无效",
    },
    "archive_failed": {"en": "Archive failed", "zh": "归档失败"},
    "archive_task_completed": {
        "en": "Archive completed successfully",
        "zh": "归档完成",
    },
    "archive_task_started": {
        "en": "Archive task started successfully",
        "zh": "归档任务已启动",
    },
    "asset_document_derived_asset": {
        "en": "Derived document text cannot be read as an input attachment.",
        "zh": "派生的文档文本不能作为输入附件读取。",
    },
    "asset_document_invalid_cursor": {
        "en": "Invalid document cursor.",
        "zh": "文档游标无效。",
    },
    "asset_document_invalid_query": {
        "en": "The document search query is invalid.",
        "zh": "文档搜索查询无效。",
    },
    "asset_document_invalid_range": {
        "en": "The requested line range is invalid.",
        "zh": "请求的行范围无效。",
    },
    "asset_document_resource_limit_exceeded": {
        "en": "The document exceeds the supported extraction size limit.",
        "zh": "文档超出支持的提取大小限制。",
    },
    "asset_document_stale_cursor": {
        "en": "The document cursor is stale; restart the read or search.",
        "zh": "文档游标已过期；请重新开始读取或搜索。",
    },
    "asset_page_range_required": {
        "en": "Native PDF viewing requires an explicit page selection; use read_asset or search_asset to read document text.",
        "zh": "原生查看 PDF 需要显式指定页码范围；请使用 read_asset 或 search_asset 读取文档文本。",
    },
    "asset_tool_context_lines_description": {
        "en": "Lines of context to include around each match.",
        "zh": "每个匹配结果周围包含的上下文行数。",
    },
    "asset_tool_cursor_description": {
        "en": "next_cursor from a previous read_asset or search_asset result.",
        "zh": "上一次 read_asset 或 search_asset 结果中的 next_cursor。",
    },
    "asset_tool_inspect": {"en": "Inspect Attachment", "zh": "查看附件"},
    "asset_tool_inspect_description": {
        "en": "Inspect metadata and capabilities for an attachment in this conversation.",
        "zh": "查看当前对话中附件的元数据和可用操作。",
    },
    "asset_tool_limit_description": {
        "en": "Maximum number of matches to return in this page.",
        "zh": "本页返回的最大匹配数量。",
    },
    "asset_tool_line_count_description": {
        "en": "Maximum number of lines to return in this page.",
        "zh": "本页返回的最大行数。",
    },
    "asset_tool_list": {"en": "Find Attachments", "zh": "查找历史附件"},
    "asset_tool_materialize": {"en": "Materialize Attachment", "zh": "物化附件"},
    "asset_tool_materialize_description": {
        "en": "Write the raw bytes of a conversation attachment into the sandbox workspace so it can be read, edited, or collected as a download link. Only works when a sandbox session is available.",
        "zh": "将当前对话中的附件原始字节写入沙箱工作区，以便后续读取、编辑或生成下载链接。仅在沙箱会话可用时生效。",
    },
    "asset_tool_materialize_path_description": {
        "en": "Destination path inside the sandbox workspace, e.g. /workspace/report.xlsx.",
        "zh": "沙箱工作区内的目标路径，例如 /workspace/report.xlsx。",
    },
    "asset_tool_query_description": {
        "en": "Literal text to find inside the document.",
        "zh": "要在文档中查找的文本。",
    },
    "asset_tool_read": {"en": "Read Attachment", "zh": "读取附件"},
    "asset_tool_read_description": {
        "en": "Read a bounded line range of a document attachment in this conversation. Continue with next_cursor until eof is true to reach the last character.",
        "zh": "按行范围读取当前对话中文档附件的有限内容。使用 next_cursor 继续读取，直到 eof 为 true 即可读到最后一个字符。",
    },
    "asset_tool_ref_description": {
        "en": "Exact reference from available attachments.",
        "zh": "从可用附件列表中使用精确引用。",
    },
    "asset_tool_search": {"en": "Search Attachment", "zh": "搜索附件"},
    "asset_tool_search_description": {
        "en": "Search the full extracted text of a document attachment and return bounded matching snippets with line numbers.",
        "zh": "搜索文档附件提取出的完整文本，返回带行号的有限匹配片段。",
    },
    "asset_tool_start_line_description": {
        "en": "One-based line number to start reading from.",
        "zh": "开始读取的起始行号（从 1 开始）。",
    },
    "asset_tool_view": {"en": "View Attachment", "zh": "读取多模态附件"},
    "audit_log_activate_user": {"en": "Activate user", "zh": "激活用户"},
    "audit_log_admin_disable_totp": {
        "en": "Admin disable user 2FA",
        "zh": "管理员禁用用户双因素认证",
    },
    "audit_log_agent_create_memory_entity": {
        "en": "Agent created memory entity",
        "zh": "Agent 创建记忆实体",
    },
    "audit_log_agent_create_memory_relation": {
        "en": "Agent created memory relation",
        "zh": "Agent 创建记忆关系",
    },
    "audit_log_agent_update_memory_entity": {
        "en": "Agent updated memory entity",
        "zh": "Agent 更新记忆实体",
    },
    "audit_log_bulk_force_password_change": {
        "en": "Bulk force password change",
        "zh": "批量强制修改密码",
    },
    "audit_log_change_password": {"en": "Change password", "zh": "修改密码"},
    "audit_log_collect_wechat_content": {
        "en": "Collect WeChat knowledge content",
        "zh": "采集微信知识内容",
    },
    "audit_log_connect_wechat_binding": {
        "en": "Authorize WeChat connection",
        "zh": "授权微信连接",
    },
    "audit_log_create_agent": {"en": "Create agent", "zh": "创建 Agent"},
    "audit_log_create_api_key": {"en": "Create API key", "zh": "创建 API 密钥"},
    "audit_log_create_feishu_knowledge_source": {
        "en": "Create Feishu knowledge synchronization source",
        "zh": "创建飞书知识库同步源",
    },
    "audit_log_create_integration": {"en": "Create integration", "zh": "创建集成"},
    "audit_log_create_kb": {"en": "Create knowledge base", "zh": "创建知识库"},
    "audit_log_create_model": {
        "en": "Create model configuration",
        "zh": "创建模型配置",
    },
    "audit_log_create_permission": {"en": "Create permission", "zh": "创建权限"},
    "audit_log_create_role": {"en": "Create role", "zh": "创建角色"},
    "audit_log_create_sso_provider": {
        "en": "Create SSO provider",
        "zh": "创建 SSO 提供商",
    },
    "audit_log_create_team": {"en": "Create team", "zh": "创建团队"},
    "audit_log_create_tool": {"en": "Create tool", "zh": "创建工具"},
    "audit_log_create_user": {"en": "Create user", "zh": "创建用户"},
    "audit_log_create_workflow": {"en": "Create workflow", "zh": "创建工作流"},
    "audit_log_deactivate_user": {"en": "Deactivate user", "zh": "停用用户"},
    "audit_log_delete_agent": {"en": "Delete agent", "zh": "删除 Agent"},
    "audit_log_delete_api_key": {"en": "Delete API key", "zh": "删除 API 密钥"},
    "audit_log_delete_feishu_knowledge_source": {
        "en": "Delete Feishu knowledge synchronization source",
        "zh": "删除飞书知识库同步源",
    },
    "audit_log_delete_integration": {"en": "Delete integration", "zh": "删除集成"},
    "audit_log_delete_kb": {"en": "Delete knowledge base", "zh": "删除知识库"},
    "audit_log_delete_memory_entity": {
        "en": "Delete memory entity",
        "zh": "删除记忆实体",
    },
    "audit_log_delete_memory_relation": {
        "en": "Delete memory relation",
        "zh": "删除记忆关系",
    },
    "audit_log_delete_message": {"en": "Delete message", "zh": "删除消息"},
    "audit_log_delete_model": {
        "en": "Delete model configuration",
        "zh": "删除模型配置",
    },
    "audit_log_delete_permission": {"en": "Delete permission", "zh": "删除权限"},
    "audit_log_delete_role": {"en": "Delete role", "zh": "删除角色"},
    "audit_log_delete_sso_provider": {
        "en": "Delete SSO provider",
        "zh": "删除 SSO 提供商",
    },
    "audit_log_delete_team": {"en": "Delete team", "zh": "删除团队"},
    "audit_log_delete_tool": {"en": "Delete tool", "zh": "删除工具"},
    "audit_log_delete_user": {"en": "Delete user", "zh": "删除用户"},
    "audit_log_delete_workflow": {"en": "Delete workflow", "zh": "删除工作流"},
    "audit_log_disable_totp": {
        "en": "Disable two-factor authentication",
        "zh": "禁用双因素认证",
    },
    "audit_log_disconnect_wechat_binding": {
        "en": "Disconnect WeChat connection",
        "zh": "断开微信连接",
    },
    "audit_log_enable_totp": {
        "en": "Enable two-factor authentication",
        "zh": "启用双因素认证",
    },
    "audit_log_exempt_password_expiration": {
        "en": "Exempt from password expiration",
        "zh": "豁免密码过期",
    },
    "audit_log_force_password_change": {
        "en": "Force password change",
        "zh": "强制修改密码",
    },
    "audit_log_login_failed": {"en": "Login failed", "zh": "登录失败"},
    "audit_log_login_success": {"en": "Login successful", "zh": "登录成功"},
    "audit_log_logout": {"en": "Logout", "zh": "登出"},
    "audit_log_not_found": {"en": "Audit log not found", "zh": "审计日志未找到"},
    "audit_log_publish_agent": {"en": "Publish agent", "zh": "发布 Agent"},
    "audit_log_regenerate_backup_codes": {
        "en": "Regenerate backup codes",
        "zh": "重新生成备份码",
    },
    "audit_log_register": {"en": "User registration", "zh": "用户注册"},
    "audit_log_reset_password": {"en": "Reset password", "zh": "重置密码"},
    "audit_log_reset_password_expiration": {
        "en": "Reset password expiration",
        "zh": "重置密码过期时间",
    },
    "audit_log_sso_login_failed": {"en": "SSO login failed", "zh": "SSO 登录失败"},
    "audit_log_sso_login_success": {"en": "SSO login", "zh": "SSO 登录"},
    "audit_log_sync_feishu_knowledge_source": {
        "en": "Synchronize Feishu knowledge source",
        "zh": "执行飞书知识库同步",
    },
    "audit_log_test_integration_failed": {
        "en": "Integration configuration check failed",
        "zh": "集成配置检查失败",
    },
    "audit_log_unpublish_agent": {"en": "Unpublish agent", "zh": "取消发布 Agent"},
    "audit_log_update_agent": {"en": "Update agent", "zh": "更新 Agent"},
    "audit_log_update_auto_notification_config": {
        "en": "Update auto notification config",
        "zh": "更新自动通知配置",
    },
    "audit_log_update_feishu_knowledge_source": {
        "en": "Update Feishu knowledge synchronization source",
        "zh": "更新飞书知识库同步源",
    },
    "audit_log_update_integration": {"en": "Update integration", "zh": "更新集成"},
    "audit_log_update_kb": {"en": "Update knowledge base", "zh": "更新知识库"},
    "audit_log_update_memory_entity": {
        "en": "Update memory entity",
        "zh": "更新记忆实体",
    },
    "audit_log_update_model": {
        "en": "Update model configuration",
        "zh": "更新模型配置",
    },
    "audit_log_update_permission": {"en": "Update permission", "zh": "更新权限"},
    "audit_log_update_role": {"en": "Update role", "zh": "更新角色"},
    "audit_log_update_settings": {"en": "Update site settings", "zh": "更新站点设置"},
    "audit_log_update_sso_provider": {
        "en": "Update SSO provider",
        "zh": "更新 SSO 提供商",
    },
    "audit_log_update_team": {"en": "Update team", "zh": "更新团队"},
    "audit_log_update_tool": {"en": "Update tool", "zh": "更新工具"},
    "audit_log_update_user": {"en": "Update user", "zh": "更新用户"},
    "audit_log_update_wechat_binding": {
        "en": "Update WeChat collection settings",
        "zh": "修改微信采集配置",
    },
    "audit_log_update_workflow": {"en": "Update workflow", "zh": "更新工作流"},
    "audit_log_use_backup_code": {"en": "Use backup code", "zh": "使用备份码"},
    "audit_log_verify_totp_failed": {
        "en": "Verify TOTP code (failed)",
        "zh": "验证 TOTP 码（失败）",
    },
    "audit_log_verify_totp_success": {
        "en": "Verify TOTP code (success)",
        "zh": "验证 TOTP 码（成功）",
    },
    "backup_code_used": {
        "en": "Backup code used. {remaining} codes remaining.",
        "zh": "备份码已使用，剩余 {remaining} 个。",
    },
    "backup_codes_regenerated": {
        "en": "Backup codes regenerated successfully",
        "zh": "备份码已重新生成",
    },
    "bad_request": {"en": "Bad request", "zh": "错误请求"},
    "bash_output_lines_omitted": {
        "en": "... [{count} lines omitted] ...",
        "zh": "... [已省略 {count} 行] ...",
    },
    "bash_output_repeated_lines": {
        "en": "[repeated {count} times]",
        "zh": "[重复 {count} 次]",
    },
    "bocha_api_key_not_configured": {
        "en": "Bocha API key is not configured",
        "zh": "博查搜索 API Key 未配置",
    },
    "bot_activity_auto_answered": {
        "en": "Answered automatically, continuing…",
        "zh": "已自动回复，继续执行…",
    },
    "bot_activity_limit_reached": {
        "en": "Maximum concurrent background tasks reached. Please wait for an existing task to finish or cancel one.",
        "zh": "已达到最大并行后台任务数上限，请等待现有任务完成或先取消一个任务。",
    },
    "bot_activity_mediating_question": {
        "en": "Handling a question from the task…",
        "zh": "正在处理任务提问…",
    },
    "bot_activity_not_found": {
        "en": "Background activity not found",
        "zh": "未找到对应的后台任务",
    },
    "bot_activity_notify_batch_completed": {
        "en": "{count} background tasks finished",
        "zh": "{count} 个后台任务已结束",
    },
    "bot_activity_notify_completed": {
        "en": "Task completed: {title}",
        "zh": "任务已完成：{title}",
    },
    "bot_activity_notify_failed": {
        "en": "Task failed: {title}",
        "zh": "任务失败：{title}",
    },
    "bot_activity_progress_running": {"en": "Working on it…", "zh": "正在执行任务…"},
    "bot_activity_timeout": {"en": "Task execution timed out.", "zh": "任务执行超时。"},
    "bot_activity_waiting_detail": {
        "en": "Waiting for: {tool_name}",
        "zh": "等待处理：{tool_name}",
    },
    "bot_activity_waiting_user_confirmation": {
        "en": "Waiting for your confirmation",
        "zh": "等待你的确认",
    },
    "bot_activity_waiting_user_input": {"en": "User input", "zh": "用户输入"},
    "bot_activity_workflow_steer_unsupported": {
        "en": "Cannot steer a running workflow activity; cancel it or wait until it finishes.",
        "zh": "运行中的工作流活动暂不支持追加指令，请先取消或等待其完成后再继续。",
    },
    "bot_escalation_intro": {
        "en": 'Before I continue with "{title}", could you confirm:',
        "zh": "关于「{title}」，需要跟你确认一下：",
    },
    "bot_escalation_options_suffix": {
        "en": " (options: {options})",
        "zh": "（可选：{options}）",
    },
    "builtin_tool_artifact": {"en": "Create Download Link", "zh": "生成下载链接"},
    "builtin_tool_artifact_description": {
        "en": "Collect final user-facing files or directories from /workspace for the interface artifact panel and return fresh download links plus preview metadata. Call this only after verifying final user-facing files. If write, edit, or bash changes a collected file, call artifact again because earlier URLs are stale snapshots. The interface displays collected artifacts automatically; do not include Markdown links, HTML links, or download URLs for collected files in the final response. Relative paths are interpreted from /workspace.",
        "zh": "收集 /workspace 中已验证的最终交付文件或目录，供界面产物面板展示，并返回最新下载链接和预览信息。仅在验证完成且文件面向最终用户时调用。如果 write、edit 或 bash 修改了已收集的文件，必须再次调用 artifact；旧链接是过期快照。界面会自动展示已收集的产物，最终回答不要包含这些已收集文件的 Markdown 链接、HTML 链接或下载 URL。相对路径从 /workspace 解析。",
    },
    "builtin_tool_artifact_param_max_size_mb_description": {
        "en": "Maximum allowed size in MB for each collected artifact. Defaults to 10.",
        "zh": "每个收集的产物允许的最大大小（MB）。默认为 10。",
    },
    "builtin_tool_artifact_param_max_total_size_mb_description": {
        "en": "Maximum total upload size in MB for all collected artifacts. Defaults to 10.",
        "zh": "所有收集的产物允许的最大总上传大小（MB）。默认为 10。",
    },
    "builtin_tool_artifact_param_paths_description": {
        "en": 'Files or directories to collect for download. Prefer object format such as [{"path":"/workspace/output/report.docx","description":"Generated report"}]. String paths such as ["output/report.docx"] are also accepted.',
        "zh": '要收集用于下载的文件或目录。推荐使用对象格式如 [{"path":"/workspace/output/report.docx","description":"生成的报告"}]。也接受字符串路径如 ["output/report.docx"]。',
    },
    "builtin_tool_bash": {"en": "Run Command", "zh": "执行命令"},
    "builtin_tool_bash_description": {
        "en": "Execute a Bash command in the sandbox workspace. Use this for running scripts, installing packages, inspecting files, and invoking CLI tools. The sandbox workspace is exposed as a real /workspace filesystem path; use paths under /workspace and set cwd to /workspace or a subdirectory. Python and Node scripts may use absolute /workspace paths or paths relative to their working directory. Root-level find scans are confined to /workspace. To install Python packages, run `python3 -m pip install <package>` or `pip install <package>`; pip commands are normalized to python3 -m pip. To run Python code, prefer writing a script with the write tool, then run `python3 /workspace/script.py`. Inline checks like `python3 -c \"print('ok')\"` are also allowed. For Node packages, use `npm install <package>` in the workspace, then run scripts with `node /workspace/script.js` or `npm run <script>`. If a module is missing, install it first instead of repeatedly retrying the same command.",
        "zh": "在沙箱工作区中执行 Bash 命令，用于运行脚本、安装包、检查文件和调用 CLI 工具。沙箱工作区以真实的 /workspace 文件系统路径暴露；使用 /workspace 下的路径并将 cwd 设为 /workspace 或其子目录。Python 和 Node 脚本可使用绝对 /workspace 路径或相对于工作目录的路径。根目录 find 扫描被限制在 /workspace 范围内。安装 Python 包请运行 `python3 -m pip install <包名>` 或 `pip install <包名>`；pip 命令会自动归一化为 python3 -m pip。运行 Python 代码时，建议先用 write 工具编写脚本，再运行 `python3 /workspace/script.py`。也允许 `python3 -c \"print('ok')\"` 等内联检查。安装 Node 包请在工作区使用 `npm install <包名>`，然后用 `node /workspace/script.js` 或 `npm run <脚本>` 运行。如果缺少模块，请先安装而不是反复重试同一命令。",
    },
    "builtin_tool_bash_param_command_description": {
        "en": "Shell command to execute. Examples: `ls -la /workspace`, `python3 -m pip install python-docx`, `python3 /workspace/create_docx.py`, `npm install mammoth`, `node /workspace/convert.js`. Use /workspace paths when referencing files created by the read/write tools.",
        "zh": "要执行的 Shell 命令。示例：`ls -la /workspace`、`python3 -m pip install python-docx`、`python3 /workspace/create_docx.py`、`npm install mammoth`、`node /workspace/convert.js`。引用 read/write 工具创建的文件时使用 /workspace 路径。",
    },
    "builtin_tool_bash_param_cwd_description": {
        "en": "Command working directory. Defaults to /workspace; use /workspace/subdir for files in subdirectories.",
        "zh": "命令的工作目录。默认为 /workspace；对于子目录中的文件使用 /workspace/subdir。",
    },
    "builtin_tool_bash_param_timeout_description": {
        "en": "Execution timeout in seconds. Increase this value for package installation, builds, or document conversion tasks.",
        "zh": "执行超时时间（秒）。对于包安装、构建或文档转换任务，请增加此值。",
    },
    "builtin_tool_calculate": {"en": "Calculate", "zh": "数学计算"},
    "builtin_tool_calculate_description": {
        "en": "Evaluate math expressions. Supports basic operators (+, -, *, /, //, %, **), math functions (sqrt, sin, cos, tan, log, exp, abs, round, min, max, floor, ceil), and constants (pi, e).",
        "zh": "计算数学表达式。支持基本运算（+, -, *, /, //, %, **）和数学函数（sqrt, sin, cos, tan, log, exp, abs, round, min, max, floor, ceil）以及常量（pi, e）。",
    },
    "builtin_tool_calculate_param_expression_description": {
        "en": "Math expression, e.g. '2 + 3 * 4', 'sqrt(16)', 'sin(pi/2)'",
        "zh": "数学表达式，如 '2 + 3 * 4', 'sqrt(16)', 'sin(pi/2)'",
    },
    "builtin_tool_edit": {"en": "Edit File", "zh": "编辑文件"},
    "builtin_tool_edit_description": {
        "en": "Apply compact snapshot-verified replace, block, cut, insert, and paste operations. Cut registers persist across calls, and unchanged targets recover after line shifts.",
        "zh": "执行经过快照校验的紧凑替换、块、剪切、插入和粘贴操作。剪切寄存器可跨调用保留，行号偏移后会恢复未变化的目标。",
    },
    "builtin_tool_edit_param_edits_description": {
        "en": "Ordered compact operations supporting ranges, approximate syntax blocks, persistent cut registers, and positional insert or paste.",
        "zh": "有序紧凑操作列表，支持范围、近似语法块、持久剪切寄存器以及按位置插入或粘贴。",
    },
    "builtin_tool_edit_param_path_description": {
        "en": "Existing text file to edit. Use a /workspace path or a relative path; paths outside /workspace are rejected.",
        "zh": "要编辑的现有文本文件。使用 /workspace 路径或相对路径；/workspace 外的路径会被拒绝。",
    },
    "builtin_tool_edit_param_tag_description": {
        "en": "Four-hex snapshot ID from read. Required for integer lines and head/tail-only operations; omit when every anchor is LINE#ID.",
        "zh": "从 read 获取的四位十六进制快照 ID。使用整数行号或仅 head/tail 操作时必填；当所有锚点为 LINE#ID 时可省略。",
    },
    "builtin_tool_fetch_webpage": {"en": "Fetch Webpage", "zh": "获取网页内容"},
    "builtin_tool_fetch_webpage_description": {
        "en": "Fetch webpage content. Read the text content of a URL for deeper inspection of search results.",
        "zh": "获取网页内容。读取指定 URL 的网页文本内容。用于深入阅读搜索结果中感兴趣的页面。",
    },
    "builtin_tool_fetch_webpage_param_max_length_description": {
        "en": "Max characters to return. Default 5000.",
        "zh": "返回内容的最大字符数，默认 5000",
    },
    "builtin_tool_fetch_webpage_param_url_description": {
        "en": "Webpage URL to fetch",
        "zh": "要获取的网页 URL",
    },
    "builtin_tool_format_datetime": {"en": "Format DateTime", "zh": "格式化日期时间"},
    "builtin_tool_format_datetime_description": {
        "en": "Format a datetime. Convert a timestamp to a formatted string.",
        "zh": "格式化日期时间。将时间戳转换为指定格式的字符串。",
    },
    "builtin_tool_format_datetime_param_format_string_description": {
        "en": "Python strftime format string, e.g. '%Y-%m-%d %H:%M:%S'",
        "zh": "Python strftime 格式字符串，如 '%Y-%m-%d %H:%M:%S'",
    },
    "builtin_tool_format_datetime_param_timestamp_description": {
        "en": "Unix timestamp (seconds). If omitted, uses current time.",
        "zh": "Unix 时间戳（秒），不提供则使用当前时间",
    },
    "builtin_tool_format_datetime_param_timezone_name_description": {
        "en": "Timezone name. Default is UTC.",
        "zh": "时区名称，默认为 UTC",
    },
    "builtin_tool_generate_image": {"en": "Generate Image", "zh": "生成图片"},
    "builtin_tool_generate_image_description": {
        "en": "Generate images from a prompt. Supports optional size, count, and reference images.",
        "zh": "根据提示词生成图片，可选设置尺寸、数量和参考图。",
    },
    "builtin_tool_generate_image_param_extra_params_description": {
        "en": "Optional provider-specific parameters",
        "zh": "可选供应商特定参数",
    },
    "builtin_tool_generate_image_param_height_description": {
        "en": "Output image height in pixels",
        "zh": "输出图片高度",
    },
    "builtin_tool_generate_image_param_images_description": {
        "en": "Optional reference images for edit/reference generation",
        "zh": "可选参考图数组",
    },
    "builtin_tool_generate_image_param_negative_prompt_description": {
        "en": "Optional negative prompt",
        "zh": "可选负面提示词",
    },
    "builtin_tool_generate_image_param_num_images_description": {
        "en": "Number of images to generate",
        "zh": "生成图片数量",
    },
    "builtin_tool_generate_image_param_prompt_description": {
        "en": "Image generation prompt",
        "zh": "图片生成提示词",
    },
    "builtin_tool_generate_image_param_quality_description": {
        "en": "Optional quality tier",
        "zh": "可选质量档位",
    },
    "builtin_tool_generate_image_param_seed_description": {
        "en": "Optional random seed",
        "zh": "可选随机种子",
    },
    "builtin_tool_generate_image_param_style_description": {
        "en": "Optional visual style hint",
        "zh": "可选风格提示",
    },
    "builtin_tool_generate_image_param_width_description": {
        "en": "Output image width in pixels",
        "zh": "输出图片宽度",
    },
    "builtin_tool_generate_video": {"en": "Generate Video", "zh": "生成视频"},
    "builtin_tool_generate_video_description": {
        "en": "Generate a short video clip from a prompt. Use this when the user asks for cinematic motion, animated scenes, or motion-based concept clips.",
        "zh": "根据提示词生成视频，可选设置时长、宽高比和风格。",
    },
    "builtin_tool_generate_video_param_aspect_ratio_description": {
        "en": "Output aspect ratio, e.g. 16:9 or 9:16",
        "zh": "输出宽高比",
    },
    "builtin_tool_generate_video_param_camera_motion_description": {
        "en": "Optional camera motion description",
        "zh": "镜头运动描述",
    },
    "builtin_tool_generate_video_param_duration_description": {
        "en": "Target video duration in seconds",
        "zh": "生成视频时长（秒）",
    },
    "builtin_tool_generate_video_param_extra_params_description": {
        "en": "Optional provider-specific parameters",
        "zh": "可选供应商特定参数",
    },
    "builtin_tool_generate_video_param_motion_intensity_description": {
        "en": "Motion intensity from 0 to 1 when supported",
        "zh": "运动强度（0-1）",
    },
    "builtin_tool_generate_video_param_prompt_description": {
        "en": "Video generation prompt",
        "zh": "视频生成提示词",
    },
    "builtin_tool_generate_video_param_seed_description": {
        "en": "Optional random seed",
        "zh": "可选随机种子",
    },
    "builtin_tool_generate_video_param_style_description": {
        "en": "Optional visual style hint",
        "zh": "可选风格提示",
    },
    "builtin_tool_get_current_time": {"en": "Get Current Time", "zh": "获取当前时间"},
    "builtin_tool_get_current_time_description": {
        "en": "Get the current time. Returns the date, time, weekday, and timestamp for a specified timezone.",
        "zh": "获取当前时间。返回指定时区的当前日期、时间、星期和时间戳。",
    },
    "builtin_tool_get_current_time_param_timezone_name_description": {
        "en": "Timezone name, e.g., 'UTC', 'Asia/Shanghai', 'America/New_York', 'Europe/London'. Default is UTC.",
        "zh": "时区名称，如 'UTC', 'Asia/Shanghai', 'America/New_York', 'Europe/London'。默认为 UTC。",
    },
    "builtin_tool_markitdown": {
        "en": "MarkItDown File Parser",
        "zh": "MarkItDown 文件解析",
    },
    "builtin_tool_markitdown_description": {
        "en": "Parse file content. Convert PDF, Word, Excel, and PowerPoint documents to text. Use this tool when a user uploads a file and wants you to analyze its content. Supported formats: PDF, Word (.docx/.doc), Excel (.xlsx/.xls), PowerPoint (.pptx/.ppt), text files (.txt/.md/.csv/.json/.html/.xml).",
        "zh": "解析文件内容。将 PDF、Word、Excel、PPT 等文档转换为文本。当用户上传文件并希望你分析其内容时使用此工具。支持的格式：PDF、Word (.docx/.doc)、Excel (.xlsx/.xls)、PowerPoint (.pptx/.ppt)、文本文件 (.txt/.md/.csv/.json/.html/.xml)。",
    },
    "builtin_tool_markitdown_param_files_url_description": {
        "en": "List of file URLs. Each URL points to a file to parse.",
        "zh": "文件 URL 列表。每个 URL 指向一个需要解析的文件。",
    },
    "builtin_tool_mongodb_query": {"en": "MongoDB Query", "zh": "MongoDB 查询"},
    "builtin_tool_mongodb_query_description": {
        "en": "Inspect a MongoDB database read-only: list collections, infer document fields, find/count documents, or run a safe aggregation pipeline. The database is chosen by the connection.",
        "zh": "以只读方式查看 MongoDB：列出集合、推断文档字段、find/count 文档或执行安全的聚合管道。数据库由连接决定。",
    },
    "builtin_tool_mysql_query": {"en": "MySQL Query", "zh": "MySQL 查询"},
    "builtin_tool_mysql_query_description": {
        "en": "Inspect a MySQL or MariaDB database read-only: describe tables and run single SELECT statements. The database is chosen by the connection.",
        "zh": "以只读方式查看 MySQL/MariaDB：查看表结构并执行单条 SELECT 语句。数据库由连接决定。",
    },
    "builtin_tool_postgresql_query": {
        "en": "PostgreSQL Query",
        "zh": "PostgreSQL 查询",
    },
    "builtin_tool_postgresql_query_description": {
        "en": "Inspect a PostgreSQL database read-only: describe tables and run single SELECT statements. The database is chosen by the connection.",
        "zh": "以只读方式查看 PostgreSQL：查看表结构并执行单条 SELECT 语句。数据库由连接决定。",
    },
    "builtin_tool_read": {"en": "Read File", "zh": "读取文件"},
    "builtin_tool_read_description": {
        "en": "Read a UTF-8 text file with LINE#ID anchors bound to a full-file snapshot. Ranges and literal search preserve original line numbers for safe edit recovery.",
        "zh": "读取带 LINE#ID 锚点的 UTF-8 文本文件；锚点绑定完整文件快照。行范围和字面文本搜索会保留原始行号，以便 edit 安全恢复。",
    },
    "builtin_tool_read_param_end_line_description": {
        "en": "Last line to inspect, inclusive. Omit to continue through the end of the file.",
        "zh": "要检查的最后一行（包含该行）。省略时读取到文件末尾。",
    },
    "builtin_tool_read_param_max_chars_description": {
        "en": "Maximum characters of hashline-formatted text to return after range and search filtering.",
        "zh": "经过行范围和搜索筛选后返回的哈希行格式文本的最大字符数。",
    },
    "builtin_tool_read_param_path_description": {
        "en": "File path to read. Use /workspace/file.txt or a relative path such as file.txt; paths outside /workspace are rejected.",
        "zh": "要读取的文件路径。使用 /workspace/file.txt 或相对路径如 file.txt；/workspace 外的路径会被拒绝。",
    },
    "builtin_tool_read_param_search_description": {
        "en": "Optional case-sensitive literal text. Only matching lines in the requested range are returned.",
        "zh": "可选的区分大小写字面文本。仅返回指定范围内包含该文本的行。",
    },
    "builtin_tool_read_param_start_line_description": {
        "en": "First line to inspect, using 1-based file line numbers. Defaults to 1.",
        "zh": "要检查的第一行，使用从 1 开始的文件行号。默认为 1。",
    },
    "builtin_tool_redis_query": {"en": "Redis Query", "zh": "Redis 查询"},
    "builtin_tool_redis_query_description": {
        "en": "Inspect a Redis database read-only: scan key names, read one key, or run an allowlisted read command. The database is chosen by the connection.",
        "zh": "以只读方式查看 Redis：扫描键名、读取单个键或执行白名单内的只读命令。数据库由连接决定。",
    },
    "builtin_tool_rss_feed_reader": {"en": "RSS Feed Reader", "zh": "RSS 订阅解析"},
    "builtin_tool_rss_feed_reader_description": {
        "en": "Fetch and parse RSS or Atom feeds, returning structured articles with titles, authors, published dates, summaries, and links.",
        "zh": "抓取并解析 RSS 或 Atom 订阅源，返回包含最新文章标题、作者、发布时间、摘要及原文链接的结构化列表。",
    },
    "builtin_tool_rss_feed_reader_param_limit_description": {
        "en": "Maximum number of articles to return. Default 10, max 30.",
        "zh": "返回的文章最大条数，默认 10，最大 30",
    },
    "builtin_tool_rss_feed_reader_param_url_description": {
        "en": "Full URL of the RSS or Atom feed (e.g. https://example.com/feed.xml)",
        "zh": "RSS 或 Atom 订阅源的完整 URL 地址（例如 https://example.com/feed.xml）",
    },
    "builtin_tool_unit_convert": {"en": "Unit Convert", "zh": "单位转换"},
    "builtin_tool_unit_convert_description": {
        "en": "Convert units. Supports length (m, km, cm, mm, mi, yd, ft, in), weight (kg, g, mg, lb, oz, t), temperature (c, f, k), area (m2, km2, ha, acre), volume (l, ml, m3, gal), time (s, ms, min, h, d, wk), and data (b, kb, mb, gb, tb).",
        "zh": "单位转换。支持长度（m, km, cm, mm, mi, yd, ft, in）、重量（kg, g, mg, lb, oz, t）、温度（c, f, k）、面积（m2, km2, ha, acre）、体积（l, ml, m3, gal）、时间（s, ms, min, h, d, wk）、数据（b, kb, mb, gb, tb）。",
    },
    "builtin_tool_unit_convert_param_from_unit_description": {
        "en": "Source unit",
        "zh": "源单位",
    },
    "builtin_tool_unit_convert_param_to_unit_description": {
        "en": "Target unit",
        "zh": "目标单位",
    },
    "builtin_tool_unit_convert_param_value_description": {
        "en": "Value to convert",
        "zh": "要转换的数值",
    },
    "builtin_tool_web_search": {"en": "Web Search", "zh": "网页搜索"},
    "builtin_tool_web_search_description": {
        "en": "Search the web. Use a search engine to find relevant information when you need up-to-date facts or research a topic.",
        "zh": "搜索网页。使用搜索引擎查找相关信息。当需要获取最新信息、查找事实或研究某个话题时使用此工具。",
    },
    "builtin_tool_web_search_param_num_results_description": {
        "en": "Number of results. Default 5, max 10.",
        "zh": "返回结果数量，默认 5，最大 10",
    },
    "builtin_tool_web_search_param_query_description": {
        "en": "Search keywords or question",
        "zh": "搜索关键词或问题",
    },
    "builtin_tool_write": {"en": "Write File", "zh": "写入文件"},
    "builtin_tool_write_description": {
        "en": "Create a UTF-8 text file or replace its complete content in the sandbox workspace. Use read followed by edit for localized changes to an existing file.",
        "zh": "在沙盒中创建 UTF-8 文本文件或替换其完整内容。对现有文件执行局部修改时，请先 read 再使用 edit。",
    },
    "builtin_tool_write_param_content_description": {
        "en": "Complete UTF-8 text content to write. Use edit instead when only a localized section needs to change.",
        "zh": "要写入的完整 UTF-8 文本内容。仅需修改局部内容时请改用 edit。",
    },
    "builtin_tool_write_param_path_description": {
        "en": "File path to write. Use /workspace/script.py, /workspace/output/result.txt, or a relative path; paths outside /workspace are rejected.",
        "zh": "要写入的文件路径。使用 /workspace/script.py、/workspace/output/result.txt 或相对路径；/workspace 外的路径会被拒绝。",
    },
    "can_only_edit_user_message": {
        "en": "Can only edit user messages",
        "zh": "只能编辑用户消息",
    },
    "can_only_regenerate_assistant": {
        "en": "Can only regenerate assistant messages",
        "zh": "只能重新生成助手消息",
    },
    "cannot_add_as_owner": {
        "en": "Cannot add member as owner",
        "zh": "不能将成员添加为所有者",
    },
    "cannot_change_owner_role": {
        "en": "Cannot change the owner's role",
        "zh": "不能更改所有者角色",
    },
    "cannot_chat_with_self": {
        "en": "You cannot start a chat with yourself.",
        "zh": "无法与自己发起聊天。",
    },
    "cannot_deactivate_superuser": {
        "en": "Cannot deactivate superuser",
        "zh": "不能禁用超级管理员",
    },
    "cannot_delete_colsland_bot": {
        "en": "Colsland Bot cannot be deleted",
        "zh": "协屿 Bot 不可删除",
    },
    "cannot_delete_default_team": {
        "en": "Cannot delete the default team",
        "zh": "不能删除默认团队",
    },
    "cannot_delete_superuser": {
        "en": "Superusers cannot be deleted",
        "zh": "超级管理员不能被删除",
    },
    "cannot_delete_superuser_account": {
        "en": "Super admin cannot delete their own account",
        "zh": "超级管理员不能删除自己的账号",
    },
    "cannot_delete_system_permission": {
        "en": "System permissions cannot be deleted",
        "zh": "系统权限不能被删除",
    },
    "cannot_delete_system_role": {
        "en": "System roles cannot be deleted",
        "zh": "系统角色不能被删除",
    },
    "cannot_disconnect_only_auth_method": {
        "en": "Cannot disconnect the only authentication method. Please set a password first.",
        "zh": "无法解除唯一的认证方式。请先设置密码。",
    },
    "cannot_modify_colsland_bot": {
        "en": "Colsland Bot cannot be modified or duplicated here",
        "zh": "协屿 Bot 不可在此修改、发布或复制",
    },
    "cannot_modify_system_role": {
        "en": "System roles cannot be modified",
        "zh": "系统角色不能被修改",
    },
    "cannot_modify_system_role_permissions": {
        "en": "System role permissions cannot be modified",
        "zh": "系统角色权限不能被修改",
    },
    "cannot_promote_to_owner": {
        "en": "Cannot promote to owner. Use transfer ownership instead",
        "zh": "不能提升为所有者，请使用转让所有权功能",
    },
    "cannot_remove_owner": {
        "en": "Cannot remove team owner. Transfer ownership first or delete the team",
        "zh": "不能移除团队所有者，请先转让所有权或删除团队",
    },
    "cannot_share_to_own_team": {
        "en": "Cannot share tool to your own team",
        "zh": "不能将工具共享给自己的团队",
    },
    "cannot_update_system_permission": {
        "en": "System permissions cannot be updated",
        "zh": "系统权限不能被修改",
    },
    "captcha_invalid": {
        "en": "Human verification failed or expired. Please try again.",
        "zh": "人机验证失败或已过期，请重试",
    },
    "captcha_required": {
        "en": "Human verification is required",
        "zh": "请完成人机验证",
    },
    "channel_approval_approved": {
        "en": "Approved. The original run will continue.",
        "zh": "已批准，原运行将继续。",
    },
    "channel_approval_invalid": {
        "en": "This confirmation is invalid, expired, or no longer pending.",
        "zh": "该确认无效、已过期或已处理。",
    },
    "channel_approval_prompt": {
        "en": "Tool confirmation required\nOperation: {operation}\nDescription: {description}\nAccount: {account}\nParameters (redacted): {parameters}\nReply with the full command /approve {code} to allow or /reject {code} to decline. Ordinary text, including 'agree' or 'reject', cannot decide this call.",
        "zh": "需要确认工具调用\n操作：{operation}\n作用：{description}\n账号：{account}\n参数（已脱敏）：{parameters}\n请回复完整命令 /approve {code} 允许，或 /reject {code} 拒绝。直接回复“同意”或“拒绝”等普通文字不能作出决定。",
    },
    "channel_approval_rejected": {
        "en": "Declined. The tool will not run; the original run will continue.",
        "zh": "已拒绝，该工具不会执行；原运行将继续。",
    },
    "channel_approval_unsupported": {
        "en": "This waiting interaction is not supported in this channel. Use /stop to stop the run.",
        "zh": "此渠道暂不支持当前等待交互，可使用 /stop 停止运行。",
    },
    "channel_approval_waiting": {
        "en": "A tool confirmation is pending. Reply with the full /approve or /reject command and execution UUID shown above; ordinary text cannot decide it.",
        "zh": "工具正在等待确认，请回复上方包含完整执行 UUID 的 /approve 或 /reject 命令；普通文字不能作出决定。",
    },
    "chat_context_summary_applied": {
        "en": "Applied a context summary before the next model call",
        "zh": "已在下一次模型调用前应用上下文摘要",
    },
    "chat_file_upload_instruction": {
        "en": "[The user uploaded the following files, please use the markitdown tool to parse the file content:]",
        "zh": "[用户上传了以下文件，请使用 markitdown 工具解析文件内容:]",
    },
    "chat_max_iterations_reached": {
        "en": "Reached the maximum tool-call iterations for this round.",
        "zh": "本轮已达到最大工具调用轮次。",
    },
    "chat_success": {"en": "Chat completed successfully", "zh": "对话完成"},
    "chunk_created": {"en": "Chunk created successfully", "zh": "分块创建成功"},
    "chunk_deleted": {"en": "Chunk deleted successfully", "zh": "分块删除成功"},
    "chunk_not_failed": {
        "en": "Only failed chunks can be retried",
        "zh": "只能重试失败的分块",
    },
    "chunk_not_found": {"en": "Chunk not found", "zh": "分块未找到"},
    "chunk_overlap_must_be_less_than_chunk_size": {
        "en": "Chunk overlap must be less than chunk size",
        "zh": "分块重叠必须小于分块大小",
    },
    "chunk_preview_failed": {
        "en": "Failed to generate chunk preview",
        "zh": "生成分块预览失败",
    },
    "chunk_preview_generated": {
        "en": "Chunk preview generated successfully",
        "zh": "分块预览生成成功",
    },
    "chunk_preview_stale": {
        "en": "The preview is out of date. Refresh the preview and try again.",
        "zh": "预览已过期，请刷新预览后重试。",
    },
    "chunk_updated": {"en": "Chunk updated successfully", "zh": "分块更新成功"},
    "chunks_failed_to_embed": {
        "en": "{failed_count}/{total_chunks} chunks failed to embed: {error}",
        "zh": "{failed_count}/{total_chunks} 个分块嵌入失败：{error}",
    },
    "chunks_still_failed_after_retry": {
        "en": "{failed_count}/{total_chunks} chunks still failed: {error}",
        "zh": "重试后仍有 {failed_count}/{total_chunks} 个分块失败：{error}",
    },
    "clouisle_builtin_tool_duplicate": {
        "en": "The package attaches the same builtin tool more than once",
        "zh": "该包重复引用了同一个内置工具",
    },
    "clouisle_checksum_mismatch": {
        "en": "Package checksum verification failed",
        "zh": "包校验和验证失败",
    },
    "clouisle_dependency_forbidden": {
        "en": "A required package dependency is not accessible",
        "zh": "无权访问必要的包依赖",
    },
    "clouisle_dependency_missing": {
        "en": "A required package dependency is missing",
        "zh": "缺少必要的包依赖",
    },
    "clouisle_import_installed": {
        "en": "Package imported successfully",
        "zh": "包导入成功",
    },
    "clouisle_import_session_expired": {
        "en": "Package import session has expired",
        "zh": "包导入会话已过期",
    },
    "clouisle_import_session_not_found": {
        "en": "Package import session not found",
        "zh": "包导入会话不存在",
    },
    "clouisle_invalid_extension": {
        "en": "Only .clouisle files are supported",
        "zh": "仅支持 .clouisle 文件",
    },
    "clouisle_invalid_resource_type": {
        "en": "Package resource type is invalid",
        "zh": "包资源类型无效",
    },
    "clouisle_invalid_zip": {
        "en": "Package ZIP file is invalid",
        "zh": "包 ZIP 文件无效",
    },
    "clouisle_kb_documents_not_updated": {
        "en": "Knowledge base documents were not updated",
        "zh": "知识库文档未更新",
    },
    "clouisle_missing_manifest": {
        "en": "Package manifest.json is missing or invalid",
        "zh": "包 manifest.json 缺失或无效",
    },
    "clouisle_missing_resource": {
        "en": "Package resource payload is missing or invalid",
        "zh": "包资源内容缺失或无效",
    },
    "clouisle_name_conflict": {
        "en": "A resource with this name already exists",
        "zh": "已存在同名资源",
    },
    "clouisle_plaintext_secret_detected": {
        "en": "Package contains a plaintext secret and was rejected",
        "zh": "包中包含明文密钥，已拒绝导入",
    },
    "clouisle_unsupported_format_version": {
        "en": "Package format version is not supported",
        "zh": "不支持该包格式版本",
    },
    "clouisle_zip_path_invalid": {
        "en": "Package contains an unsafe file path",
        "zh": "包中包含不安全的文件路径",
    },
    "clouisle_zip_too_large": {"en": "Package file is too large", "zh": "包文件过大"},
    "code_execution_failed": {"en": "Code execution failed", "zh": "代码执行失败"},
    "code_tool_execution_failed": {
        "en": "Code tool execution failed",
        "zh": "代码工具执行失败",
    },
    "colsland_bot_default_name": {"en": "Colsland Bot", "zh": "协屿 Bot"},
    "context_budget_exceeded": {
        "en": "The required context exceeds the model's capacity. Shorten your message or attachments, reduce enabled tools, or choose a model with a larger context window.",
        "zh": "必要的上下文超出模型容量。请缩短消息或附件、减少启用的工具，或选择上下文窗口更大的模型。",
    },
    "context_summarization_failed": {
        "en": "Please clear or shorten the conversation history, then try again.",
        "zh": "请清理或缩短会话历史后重试。",
    },
    "conversation_access_denied": {
        "en": "You are not a participant in this conversation",
        "zh": "你不是该会话的参与者",
    },
    "conversation_created": {
        "en": "Conversation created successfully",
        "zh": "对话创建成功",
    },
    "conversation_deleted": {
        "en": "Conversation deleted successfully",
        "zh": "对话删除成功",
    },
    "conversation_not_found": {"en": "Conversation not found", "zh": "对话未找到"},
    "conversation_updated": {
        "en": "Conversation updated successfully",
        "zh": "对话更新成功",
    },
    "conversations_deleted": {
        "en": "Conversations deleted successfully",
        "zh": "对话批量删除成功",
    },
    "could_not_validate_credentials": {
        "en": "Could not validate credentials",
        "zh": "无法验证凭证",
    },
    "current_password_incorrect": {
        "en": "Current password is incorrect",
        "zh": "当前密码不正确",
    },
    "custom_image_provider_requires_base_url": {
        "en": "Custom image provider requires base_url",
        "zh": "自定义图像供应商需要配置 base_url",
    },
    "custom_parser_failed_placeholder": {
        "en": "[Custom parser failed]",
        "zh": "[自定义解析器失败]",
    },
    "custom_parser_filename": {"en": "Parser error", "zh": "解析错误"},
    "custom_tool_not_found": {
        "en": "Custom tool '{tool_name}' not found",
        "zh": "未找到自定义工具“{tool_name}”",
    },
    "dashscope_api_error": {"en": "DashScope API error", "zh": "DashScope API 错误"},
    "dashscope_endpoint_not_found": {
        "en": "DashScope endpoint not found",
        "zh": "未找到 DashScope 接口端点",
    },
    "dashscope_rate_limit_exceeded": {
        "en": "DashScope rate limit exceeded",
        "zh": "DashScope 触发速率限制",
    },
    "dashscope_request_timeout": {
        "en": "DashScope request timeout",
        "zh": "DashScope 请求超时",
    },
    "dashscope_task_missing_id": {
        "en": "DashScope task did not return a task_id",
        "zh": "DashScope 任务未返回 task_id",
    },
    "dashscope_task_not_found": {
        "en": "DashScope task not found",
        "zh": "未找到 DashScope 任务",
    },
    "dashscope_task_polling_timed_out": {
        "en": "DashScope task polling timed out",
        "zh": "DashScope 任务轮询超时",
    },
    "database_connection_failed": {
        "en": "Database connection failed",
        "zh": "数据库连接失败",
    },
    "database_engine_unsupported": {
        "en": "This database engine is not supported by the builtin database tools",
        "zh": "内置数据库工具不支持该数据库引擎",
    },
    "database_host_cannot_be_resolved": {
        "en": "Database host cannot be resolved",
        "zh": "无法解析数据库主机",
    },
    "database_host_invalid": {
        "en": "Invalid database host or URL",
        "zh": "数据库主机或 URL 无效",
    },
    "database_host_not_allowed": {
        "en": "Database host is not allowed",
        "zh": "不允许访问该数据库主机",
    },
    "deepseek_api_key_not_configured": {
        "en": "DeepSeek API key is not configured",
        "zh": "DeepSeek API Key 未配置",
    },
    "document_created": {"en": "Document created successfully", "zh": "文档创建成功"},
    "document_deleted": {"en": "Document deleted successfully", "zh": "文档删除成功"},
    "document_extraction_decode_failed": {
        "en": "The extracted document text could not be decoded as UTF-8.",
        "zh": "提取出的文档文本无法按 UTF-8 解码。",
    },
    "document_extraction_empty": {
        "en": "No text could be extracted from this document.",
        "zh": "无法从该文档中提取文本。",
    },
    "document_is_processing": {
        "en": "Document is currently being processed, please wait",
        "zh": "文档正在处理中，请稍候",
    },
    "document_missing_source": {
        "en": "Document is missing both file_path and source_url",
        "zh": "文档缺少 file_path 和 source_url",
    },
    "document_no_chunks_generated": {
        "en": "No chunks were generated from the document",
        "zh": "文档未生成任何分块",
    },
    "document_no_source": {
        "en": "Document has no file or URL source",
        "zh": "文档没有文件或URL来源",
    },
    "document_not_found": {"en": "Document not found", "zh": "文档未找到"},
    "document_not_in_error_state": {
        "en": "Document is not in error state",
        "zh": "文档不在错误状态",
    },
    "document_not_pending": {
        "en": "Document is not in pending status",
        "zh": "文档不是待处理状态",
    },
    "document_process_failed": {
        "en": "Failed to process document",
        "zh": "文档处理失败",
    },
    "document_processed": {
        "en": "Document processed successfully",
        "zh": "文档处理成功",
    },
    "document_processing": {
        "en": "Document is currently being processed",
        "zh": "文档正在处理中",
    },
    "document_processing_failed": {
        "en": "Document processing failed",
        "zh": "文档处理失败",
    },
    "document_processing_failed_generic": {
        "en": "Document processing failed",
        "zh": "文档处理失败",
    },
    "document_processing_started": {
        "en": "Document processing started",
        "zh": "文档处理已开始",
    },
    "document_rechunk_started": {
        "en": "Document re-chunking started",
        "zh": "文档重新分块已开始",
    },
    "document_reprocess_started": {
        "en": "Document reprocessing started",
        "zh": "文档重新处理已开始",
    },
    "document_tool_attach_block": {"en": "Attach document asset", "zh": "添加文档资源"},
    "document_tool_outline": {"en": "Document outline", "zh": "文档大纲"},
    "document_tool_read_block": {"en": "Read document block", "zh": "读取文档块"},
    "document_tool_read_section": {"en": "Read document section", "zh": "读取文档章节"},
    "document_tool_search": {"en": "Search document", "zh": "搜索文档"},
    "document_updated": {"en": "Document updated successfully", "zh": "文档更新成功"},
    "document_uploaded": {"en": "Document uploaded successfully", "zh": "文档上传成功"},
    "duplicate_input_parameter_names": {
        "en": "Duplicate input parameter names found: {names}",
        "zh": "发现重复的输入参数名称：{names}",
    },
    "duplicate_name": {"en": "Name already exists", "zh": "名称已存在"},
    "email_already_registered": {
        "en": "Email already registered",
        "zh": "邮箱已被注册",
    },
    "email_already_verified": {
        "en": "Email has already been verified",
        "zh": "邮箱已验证",
    },
    "email_code_body_text": {
        "en": "Your verification code is: {code}\nThis code is valid for 10 minutes.",
        "zh": "您的验证码是：{code}\n验证码 10 分钟内有效。",
    },
    "email_code_subject": {
        "en": "【{site_name}】Verification Code",
        "zh": "【{site_name}】验证码",
    },
    "email_code_validity": {
        "en": "This code is valid for 10 minutes.",
        "zh": "验证码 10 分钟内有效。",
    },
    "email_exists": {"en": "Email already exists", "zh": "邮箱已存在"},
    "email_footer": {
        "en": "This email was sent automatically by {site_name}. Please do not reply.",
        "zh": "此邮件由 {site_name} 系统自动发送，请勿回复。",
    },
    "email_greeting": {"en": "Hello,", "zh": "您好，"},
    "email_not_found": {"en": "Email not found", "zh": "邮箱未找到"},
    "email_not_verified": {
        "en": "Please verify your email before logging in",
        "zh": "请先验证您的邮箱",
    },
    "email_or_enter_code": {
        "en": "Or enter the verification code manually:",
        "zh": "或手动输入验证码：",
    },
    "email_profile_email_confirm_button": {
        "en": "Confirm New Email",
        "zh": "确认新邮箱",
    },
    "email_profile_email_heading": {
        "en": "Confirm Your New Email",
        "zh": "确认您的新邮箱",
    },
    "email_profile_email_ignore_notice": {
        "en": "If you did not request this email change, please ignore this email. Your current email will remain unchanged.",
        "zh": "如非本人发起的邮箱变更，请忽略此邮件，您的当前邮箱将保持不变。",
    },
    "email_profile_email_intro": {
        "en": "You are updating the email for your {site_name} account. Please confirm the new email.",
        "zh": "您正在更新 {site_name} 账户的邮箱，请确认新邮箱。",
    },
    "email_profile_email_subject": {
        "en": "【{site_name}】Confirm Your New Email",
        "zh": "【{site_name}】确认新邮箱",
    },
    "email_queued": {
        "en": "Emails have been queued for sending",
        "zh": "邮件已加入发送队列",
    },
    "email_quota_insufficient": {
        "en": "Insufficient email quota for this batch. Reduce the number of recipients.",
        "zh": "邮件配额不足，请减少收件人数量",
    },
    "email_rate_limit_exceeded": {
        "en": "Email sending rate limit exceeded. Please try again later.",
        "zh": "邮件发送频率超限，请稍后再试",
    },
    "email_recipient_greeting": {"en": "Hi {name},", "zh": "您好，{name}，"},
    "email_required": {
        "en": "Email is required for SSO registration",
        "zh": "SSO 注册需要邮箱地址",
    },
    "email_reset_button": {"en": "Reset Password", "zh": "重置密码"},
    "email_reset_link_text": {
        "en": "Or click the link to reset your password:\n{verify_url}\n\n",
        "zh": "或点击链接重置密码：\n{verify_url}\n\n",
    },
    "email_reset_password_heading": {"en": "Reset Password", "zh": "重置密码"},
    "email_reset_password_ignore_notice": {
        "en": "If you did not request this, please ignore this email and change your password immediately.",
        "zh": "如非本人操作，请忽略此邮件并立即修改密码。",
    },
    "email_reset_password_intro": {
        "en": "You are resetting the password for {site_name}. Please complete verification.",
        "zh": "您正在重置 {site_name} 的密码，请完成验证。",
    },
    "email_reset_password_subject": {
        "en": "【{site_name}】Reset Password",
        "zh": "【{site_name}】重置密码",
    },
    "email_send_failed": {"en": "Failed to send email", "zh": "邮件发送失败"},
    "email_send_too_frequent": {
        "en": "Please wait before requesting another email",
        "zh": "请稍后再请求发送邮件",
    },
    "email_team_prefix": {"en": "Team", "zh": "团队"},
    "email_user_prefix": {"en": "User", "zh": "用户"},
    "email_verification_heading": {"en": "Email Verification", "zh": "邮箱验证"},
    "email_verification_ignore_notice": {
        "en": "If this wasn't you, please ignore this email.",
        "zh": "如非本人操作，请忽略此邮件。",
    },
    "email_verification_intro": {
        "en": "You are registering for {site_name}. Please complete email verification.",
        "zh": "您正在注册 {site_name}，请完成邮箱验证。",
    },
    "email_verification_subject": {
        "en": "【{site_name}】Email Verification",
        "zh": "【{site_name}】邮箱验证",
    },
    "email_verified_success": {
        "en": "Email verified successfully",
        "zh": "邮箱验证成功",
    },
    "email_verify_button": {"en": "Verify Email", "zh": "验证邮箱"},
    "email_verify_link_text": {
        "en": "Or click the link to complete verification:\n{verify_url}\n\n",
        "zh": "或点击链接完成验证：\n{verify_url}\n\n",
    },
    "email_view_details": {"en": "View Details", "zh": "查看详情"},
    "embed_api_key_required": {
        "en": "API key is required for embed access",
        "zh": "嵌入访问需要 API 密钥",
    },
    "embed_domain_not_allowed": {
        "en": "This domain is not allowed to embed this resource",
        "zh": "此域名不允许嵌入此资源",
    },
    "embed_not_enabled": {
        "en": "Embedding is not enabled for this resource",
        "zh": "此资源未启用嵌入功能",
    },
    "embedding_model_locked_after_kb_creation": {
        "en": "Embedding model cannot be changed after knowledge base creation",
        "zh": "知识库创建后不可修改嵌入模型",
    },
    "feishu_agent_agent_none": {"en": "not selected yet", "zh": "尚未选择"},
    "feishu_agent_agent_unavailable": {
        "en": "That Agent is not available to you right now.",
        "zh": "该智能体当前不可用。",
    },
    "feishu_agent_agents_footer": {
        "en": "Send /use <number> to switch the Agent.",
        "zh": "发送 /使用 <编号> 切换智能体。",
    },
    "feishu_agent_agents_header": {
        "en": "Agents you can use (send /use <number> to switch):",
        "zh": "你可以使用的智能体（发送 /使用 <编号> 切换）：",
    },
    "feishu_agent_answer_invalid_choice": {
        "en": "Please choose one of: {options}",
        "zh": "请选择以下之一：{options}",
    },
    "feishu_agent_answer_required": {
        "en": "This question still needs an answer: {question}",
        "zh": "这个问题仍需要回答：{question}",
    },
    "feishu_agent_answer_text_required": {
        "en": "Please answer the pending question with text; attachments cannot answer it.",
        "zh": "请用文字回答当前问题，附件不能作为问题答案。",
    },
    "feishu_agent_attachments_disabled": {
        "en": "This Agent does not accept attachments.",
        "zh": "当前智能体未启用附件，请先开启附件功能。",
    },
    "feishu_agent_busy": {
        "en": "The previous message is still being processed. Please wait for it to finish.",
        "zh": "上一条消息仍在处理中，请等待完成。",
    },
    "feishu_agent_channel_disabled": {
        "en": "The Feishu channel is no longer active. Open the conversation in the web app.",
        "zh": "飞书通道已停用，请在网页应用中查看对话。",
    },
    "feishu_agent_chat_agent_unavailable": {
        "en": "This agent is not available for Feishu agent chat. Choose a published agent on an active team that you can access.",
        "zh": "该智能体不可用于飞书智能体对话。请选择您可访问的、属于有效团队的已发布智能体。",
    },
    "feishu_agent_chat_agent_unpublished": {
        "en": "Only published agents can answer Feishu messages. Publish the agent first.",
        "zh": "只有已发布的智能体才能回复飞书消息，请先发布该智能体。",
    },
    "feishu_agent_file_too_large": {
        "en": "The attachment exceeds the Agent's size limit.",
        "zh": "附件大小超过当前智能体限制。",
    },
    "feishu_agent_file_type_unsupported": {
        "en": "This attachment type is not allowed by the Agent.",
        "zh": "当前智能体不允许此附件类型。",
    },
    "feishu_agent_help": {
        "en": "Commands: /agents lists the Agents you can use; /use <number> switches the Agent; /new starts a new conversation; /stop stops the task and cancels queued messages; /status shows status; /help shows help.",
        "zh": "命令：/智能体（/agents）查看可用智能体；/使用（/use）<编号> 切换智能体；/新对话（/new）开始新对话；/停止（/stop）停止任务并取消排队消息；/状态（/status）查看状态；/帮助（/help）查看帮助。",
    },
    "feishu_agent_media_failed": {
        "en": "Unable to read the Feishu attachment. Check the bot's message resource permission and try again.",
        "zh": "无法读取飞书附件，请检查机器人的消息资源读取权限后重试。",
    },
    "feishu_agent_new_conversation": {
        "en": "Your next message will start a new conversation.",
        "zh": "下一条消息将开始新的对话。",
    },
    "feishu_agent_no_agents": {
        "en": "No Agent is available to you in Feishu yet. Ask an administrator to publish one.",
        "zh": "你暂时没有可在飞书中使用的智能体，请联系管理员发布。",
    },
    "feishu_agent_no_output": {
        "en": "The Agent finished without producing a visible reply.",
        "zh": "Agent 已完成，但没有产生可见回复。",
    },
    "feishu_agent_questions_partial": {
        "en": "Answered {done} of {total} questions. Send the remaining answer.",
        "zh": "已回答 {total} 个问题中的 {done} 个，请发送剩余答案。",
    },
    "feishu_agent_received": {"en": "🤔Thinking...", "zh": "🤔思考中..."},
    "feishu_agent_run_failed": {
        "en": "The Agent task did not finish. Open the conversation for details.",
        "zh": "Agent 任务未完成，请打开对话查看详情。",
    },
    "feishu_agent_status": {
        "en": "Agent: {agent} — Status: {status}",
        "zh": "智能体：{agent} — 状态：{status}",
    },
    "feishu_agent_stopped": {
        "en": "Stopped. Queued messages were cancelled.",
        "zh": "已停止，排队中的消息已取消。",
    },
    "feishu_agent_too_many_files": {
        "en": "Too many attachments for this Agent.",
        "zh": "附件数量超过当前智能体限制。",
    },
    "feishu_agent_use_current": {
        "en": "Already using {agent}.",
        "zh": "正在使用 {agent}。",
    },
    "feishu_agent_use_invalid": {
        "en": "That Agent is not in your list. Send /agents to see the ones you can use.",
        "zh": "该智能体不在你的可用列表中，请发送 /智能体 查看。",
    },
    "feishu_agent_use_missing": {
        "en": "Send /use with the number of an Agent from /agents.",
        "zh": "请发送 /使用 <编号>，编号来自 /智能体 列表。",
    },
    "feishu_agent_use_selected": {
        "en": "Now using {agent}. Your next message goes to it.",
        "zh": "已切换到 {agent}，下一条消息将发送给它。",
    },
    "feishu_api_error": {
        "en": "Feishu rejected the request: {error}",
        "zh": "飞书拒绝了该请求：{error}",
    },
    "feishu_directory_sync_disabled": {
        "en": "Enable the Feishu integration and its directory sync capability before browsing or syncing departments.",
        "zh": "请先启用飞书集成及其通讯录同步能力，再浏览或同步部门。",
    },
    "feishu_document_source_managed": {
        "en": "This document is managed by Feishu synchronization. Manage it through its synchronization source.",
        "zh": "该文档由飞书同步管理，请通过同步源管理其内容。",
    },
    "feishu_kb_has_sync_sources": {
        "en": "Delete this knowledge base's Feishu synchronization sources before deleting the knowledge base.",
        "zh": "请先删除该知识库的飞书同步源，再删除知识库。",
    },
    "feishu_knowledge_api_error": {
        "en": "Feishu knowledge API rejected the request (code {code}, HTTP {status}).",
        "zh": "飞书知识库接口拒绝了请求（错误码 {code}，HTTP {status}）。",
    },
    "feishu_knowledge_connection_failed": {
        "en": "Unable to connect to Feishu. Check application configuration and network connectivity.",
        "zh": "无法连接飞书，请检查应用配置和网络连接。",
    },
    "feishu_knowledge_conversion_failed": {
        "en": "Feishu document conversion failed: the content contains unsupported elements or an incomplete document structure. This is not an embedding model configuration error; check the source content.",
        "zh": "飞书文档内容转换失败：内容包含尚不支持的元素，或文档结构不完整。这不是 Embedding 模型配置错误；请检查原文内容。",
    },
    "feishu_knowledge_disabled": {
        "en": "Enable the Feishu integration and this synchronization source before syncing.",
        "zh": "请先启用飞书集成及该同步源，再执行同步。",
    },
    "feishu_knowledge_missing_api_permissions": {
        "en": "The Feishu app lacks API permissions (99991672). Required scopes for the failed API: {scopes} (follow the API permission page). Request these permissions under Feishu Open Platform → this app → Permissions, publish the app version, obtain administrator approval, then retry.",
        "zh": "飞书应用缺少 API 权限（99991672）。当前失败接口要求的权限：{scopes}（以飞书权限页说明为准）。请在飞书开放平台 → 当前应用 → 权限管理申请这些权限，完成版本发布及管理员审批后重试。",
    },
    "feishu_knowledge_partial_failure": {
        "en": "Some documents could not be synchronized. Check the synchronization results.",
        "zh": "部分文档同步失败，请查看同步结果。",
    },
    "feishu_knowledge_processing_failed": {
        "en": "The imported document could not be indexed. Check the knowledge base embedding configuration.",
        "zh": "同步文档索引失败，请检查目标知识库的向量模型配置。",
    },
    "feishu_knowledge_publish_failed": {
        "en": "Unable to queue synchronization. Check the task broker and try again.",
        "zh": "无法提交同步任务，请检查任务队列后重试。",
    },
    "feishu_knowledge_required_scopes_unknown": {
        "en": "Feishu did not return scope names; check the API permission requirements in Open Platform",
        "zh": "飞书未返回具体权限名称，请查看开放平台中对应接口的权限要求",
    },
    "feishu_knowledge_resource_access_denied": {
        "en": "The Feishu app cannot access the target Wiki space or document. Ask the space administrator to add the app/bot as a member and grant access to the document. API permissions and resource access must be granted separately.",
        "zh": "飞书应用无权访问目标知识空间或文档。请让知识空间管理员将该应用／机器人添加为成员，并确认其可访问目标文档；API 权限与资源访问权限需要分别授权。",
    },
    "feishu_knowledge_source_busy": {
        "en": "This synchronization source is busy. Wait for the current operation to finish.",
        "zh": "该同步源正在执行操作，请等待当前操作结束。",
    },
    "feishu_knowledge_source_exists": {
        "en": "This Feishu space is already connected to the selected knowledge base.",
        "zh": "该飞书知识空间已连接到所选知识库。",
    },
    "feishu_knowledge_source_not_found": {
        "en": "Feishu knowledge synchronization source not found.",
        "zh": "飞书知识库同步源不存在。",
    },
    "feishu_knowledge_space_unavailable": {
        "en": "The selected Feishu knowledge space is unavailable to the application. Check its resource permissions.",
        "zh": "飞书应用无法访问所选知识空间，请检查应用的资源访问权限。",
    },
    "feishu_knowledge_sync_failed": {
        "en": "Feishu knowledge synchronization failed. Check the source and try again.",
        "zh": "飞书知识库同步失败，请检查同步源后重试。",
    },
    "feishu_knowledge_target_unavailable": {
        "en": "The target knowledge base is unavailable or inactive.",
        "zh": "目标知识库不可用或未启用。",
    },
    "feishu_knowledge_unsupported_type": {
        "en": "Unsupported Feishu content type or file format: {type}. Mindnote has no public content API.",
        "zh": "不支持的飞书内容类型或文件格式：{type}。思维笔记暂无公开内容读取 API。",
    },
    "feishu_not_configured": {
        "en": "Save the Feishu app ID and app secret before browsing or syncing departments.",
        "zh": "请先保存飞书 App ID 和 App Secret，再浏览或同步部门。",
    },
    "feishu_notification_not_configured": {
        "en": "Save the Feishu app ID and app secret, then grant the app permission to send direct messages.",
        "zh": "请保存飞书 App ID 和 App Secret，并授予应用发送私聊消息的权限。",
    },
    "feishu_notification_not_enabled": {
        "en": "Enable the Feishu integration and its notifications capability before sending notifications.",
        "zh": "请先启用飞书集成及其通知能力，再发送通知。",
    },
    "feishu_secret_undecryptable": {
        "en": "The stored Feishu app secret cannot be decrypted. Save the app secret again.",
        "zh": "已保存的飞书应用密钥无法解密，请重新保存应用密钥。",
    },
    "feishu_test_recipient_unavailable": {
        "en": "Select an active user linked to Feishu.",
        "zh": "请选择已绑定飞书的启用用户。",
    },
    "fetch_webpage_http_error": {
        "en": "HTTP error: {status_code}",
        "zh": "HTTP 错误：{status_code}",
    },
    "fetch_webpage_unsupported_scheme": {
        "en": "Unsupported URL scheme, only HTTP/HTTPS links are supported",
        "zh": "不支持的 URL 协议，仅支持 HTTP/HTTPS 链接",
    },
    "file_deleted": {"en": "File deleted successfully", "zh": "文件删除成功"},
    "file_download_failed": {
        "en": "Failed to download the external attachment.",
        "zh": "下载外部附件失败。",
    },
    "file_header": {"en": "## File: {filename}", "zh": "## 文件: {filename}"},
    "file_header_indexed": {
        "en": "## File {index}: {filename}",
        "zh": "## 文件 {index}: {filename}",
    },
    "file_header_truncated_suffix": {
        "en": " (truncated, original length: {length} characters)",
        "zh": " (已截断，原始长度: {length} 字符)",
    },
    "file_name_required": {"en": "File name is required", "zh": "文件名不能为空"},
    "file_not_found": {"en": "File not found", "zh": "文件不存在"},
    "file_parse_error": {"en": "Failed to parse file", "zh": "文件解析失败"},
    "file_parse_failed_placeholder": {
        "en": "[File parsing failed]",
        "zh": "[文件解析失败]",
    },
    "file_parsed": {"en": "File parsed successfully", "zh": "文件解析成功"},
    "file_required": {"en": "File is required", "zh": "请上传文件"},
    "file_too_large": {"en": "File too large", "zh": "文件过大"},
    "file_uploaded": {"en": "File uploaded successfully", "zh": "文件上传成功"},
    "files_parsed": {"en": "Files parsed successfully", "zh": "文件批量解析成功"},
    "forbidden": {"en": "Forbidden", "zh": "禁止访问"},
    "force_password_change_required": {
        "en": "You are required to change your password before continuing.",
        "zh": "您需要先修改密码才能继续。",
    },
    "google_image_generation_blocked_by_safety_filters": {
        "en": "Google image generation was blocked by safety filters",
        "zh": "Google 图像生成被安全过滤器拦截",
    },
    "google_image_model_returned_no_image_output": {
        "en": "Google image model returned no image output",
        "zh": "Google 图像模型未返回图像输出",
    },
    "google_reference_image_missing_source": {
        "en": "Google reference image must include url, base64, or file_path",
        "zh": "Google 参考图像必须包含 url、base64 或 file_path",
    },
    "http_tool_request_failed_status": {
        "en": "HTTP request failed with status {status_code}",
        "zh": "HTTP 请求失败，状态码：{status_code}",
    },
    "http_tool_url_host_cannot_be_resolved": {
        "en": "HTTP URL host cannot be resolved",
        "zh": "无法解析 HTTP URL 主机",
    },
    "http_tool_url_host_not_allowed": {
        "en": "HTTP URL host is not allowed",
        "zh": "不允许访问该 HTTP URL 主机",
    },
    "http_tool_url_invalid": {"en": "Invalid HTTP URL", "zh": "HTTP URL 无效"},
    "http_tool_url_template_values_missing": {
        "en": "HTTP URL is missing values for template fields: {fields}",
        "zh": "HTTP URL 缺少模板字段的值：{fields}",
    },
    "im_attachment_mismatch": {
        "en": "The retried message references a different attachment",
        "zh": "重试消息引用的附件与首次发送不一致",
    },
    "image_generation_exceeds_agent_limit": {
        "en": "Image generation request exceeds the agent limit ({max_images})",
        "zh": "图片生成请求超出当前智能体限制（{max_images}）",
    },
    "image_generation_failed": {
        "en": "Image generation failed: {error}",
        "zh": "图片生成失败：{error}",
    },
    "image_generation_invalid_quality": {
        "en": "Image quality '{quality}' is not supported. Supported values: {supported}",
        "zh": "图片质量“{quality}”不受支持。支持的值：{supported}",
    },
    "image_generation_not_enabled_for_agent": {
        "en": "Image generation is not enabled for this agent",
        "zh": "当前智能体未启用图片生成",
    },
    "image_generation_succeeded": {
        "en": "Image generation succeeded. Generated {count} images using model {model}. Prompt: {prompt}. The generated images are already displayed by the interface. Do not include Markdown or HTML images, and do not invent image URLs in the final response.",
        "zh": "图片生成成功。使用模型 {model} 生成了 {count} 张图片。提示词：{prompt}。生成的图片已由界面展示，最终回复中不要输出 Markdown 或 HTML 图片，也不要编造图片地址。",
    },
    "image_no_text_extracted": {
        "en": "No readable text was found in this image. Add a vision model to generate a visual description, or upload an image that contains text.",
        "zh": "图片中未识别到可用文字。可配置视觉模型生成图像描述，或上传包含文字的图片。",
    },
    "image_reference_image_index_out_of_range": {
        "en": "Reference image index {index} is out of range. Available conversation images: {count}",
        "zh": "参考图片索引 {index} 超出范围。可用会话图片数量：{count}",
    },
    "image_reference_images_conflict": {
        "en": "Use either explicit reference images or conversation image indexes, not both",
        "zh": "请仅使用显式参考图或会话图片索引之一，不能同时使用",
    },
    "image_reference_images_disabled": {
        "en": "Reference images are disabled for this agent",
        "zh": "当前智能体已禁用参考图",
    },
    "image_reference_invalid_uploaded_image": {
        "en": "Conversation image #{index} does not contain usable image data",
        "zh": "会话图片 #{index} 不包含可用的图片数据",
    },
    "image_reference_no_uploaded_images": {
        "en": "No conversation images are available for the selected reference indexes",
        "zh": "当前没有可用于所选参考索引的会话图片",
    },
    "image_to_video_removed_from_project": {
        "en": "Image-to-video has been removed from the project",
        "zh": "项目已移除图生视频功能",
    },
    "image_understanding_failed": {
        "en": "Image understanding failed. Check that the configured image model endpoint and credentials are available.",
        "zh": "图片理解失败，请检查配置的图片模型地址与凭证是否可用。",
    },
    "inactive_user": {"en": "Inactive user", "zh": "用户未激活"},
    "incorrect_email_or_password": {
        "en": "Incorrect email or password",
        "zh": "邮箱或密码错误",
    },
    "insufficient_permission": {
        "en": "Insufficient permission to access this tool",
        "zh": "权限不足，无法访问此工具",
    },
    "insufficient_privileges": {"en": "Insufficient privileges", "zh": "权限不足"},
    "integration_builtin_cannot_delete": {
        "en": "Builtin integrations cannot be deleted",
        "zh": "内置集成不能删除",
    },
    "integration_config_error_generic": {
        "en": "Integration configuration check failed",
        "zh": "集成配置检查失败",
    },
    "integration_config_valid": {
        "en": "Integration configuration is valid",
        "zh": "集成配置有效",
    },
    "integration_feature_disabled": {
        "en": "This integration feature is disabled. Contact an administrator to enable it.",
        "zh": "此集成功能已停用，请联系管理员启用。",
    },
    "integration_invalid_configuration": {
        "en": "Invalid integration configuration or capability",
        "zh": "集成配置或能力无效",
    },
    "integration_name_exists": {
        "en": "Integration name already exists",
        "zh": "集成名称已存在",
    },
    "integration_not_found": {"en": "Integration not found", "zh": "集成未找到"},
    "internal_error": {"en": "Internal server error", "zh": "内部服务错误"},
    "internal_server_error": {"en": "Internal Server Error", "zh": "服务器内部错误"},
    "invalid_api_key": {"en": "Invalid API key", "zh": "无效的 API 密钥"},
    "invalid_api_key_format": {
        "en": "Invalid API key format. Must start with 'clou_'",
        "zh": "无效的 API 密钥格式。必须以 'clou_' 开头",
    },
    "invalid_conversation_type": {
        "en": "Attachments are only supported in direct conversations",
        "zh": "仅单聊会话支持附件",
    },
    "invalid_credentials": {"en": "Invalid credentials", "zh": "凭证无效"},
    "invalid_dashscope_api_key": {
        "en": "Invalid DashScope API key",
        "zh": "无效的 DashScope API Key",
    },
    "invalid_document_cursor": {
        "en": "Invalid or stale document cursor",
        "zh": "文档游标无效或已过期",
    },
    "invalid_document_type": {
        "en": "Invalid document type. Supported: PDF, DOCX, TXT, MD, HTML, CSV, XLSX, JSON",
        "zh": "不支持的文档类型。支持：PDF、DOCX、TXT、MD、HTML、CSV、XLSX、JSON",
    },
    "invalid_file_type": {"en": "Invalid file type", "zh": "不支持的文件类型"},
    "invalid_input": {
        "en": "Provide a user ID, username, or email address.",
        "zh": "请提供用户 ID、用户名或邮箱地址。",
    },
    "invalid_kling_api_key": {
        "en": "Invalid Kling API key",
        "zh": "无效的 Kling API Key",
    },
    "invalid_luma_api_key": {"en": "Invalid Luma API key", "zh": "无效的 Luma API Key"},
    "invalid_mcp_tool_name": {
        "en": "Invalid MCP tool name",
        "zh": "无效的 MCP 工具名称",
    },
    "invalid_mcp_tool_name_format": {
        "en": "Invalid MCP tool name format: {tool_name}",
        "zh": "无效的 MCP 工具名称格式：{tool_name}",
    },
    "invalid_minimax_api_key": {
        "en": "Invalid MiniMax API key",
        "zh": "无效的 MiniMax API Key",
    },
    "invalid_notification_channels": {
        "en": "Unsupported notification channel(s): {channels}",
        "zh": "不支持的通知渠道：{channels}",
    },
    "invalid_notification_scope": {
        "en": "Invalid notification scope",
        "zh": "通知范围无效",
    },
    "invalid_notification_type": {
        "en": "Invalid notification type: {type_key}",
        "zh": "无效的通知类型：{type_key}",
    },
    "invalid_pika_api_key": {"en": "Invalid Pika API key", "zh": "无效的 Pika API Key"},
    "invalid_request": {"en": "Invalid request", "zh": "无效的请求"},
    "invalid_request_timeout": {
        "en": "Request timeout must be a finite positive number",
        "zh": "请求超时必须是有限的正数",
    },
    "invalid_runway_api_key": {
        "en": "Invalid Runway API key",
        "zh": "无效的 Runway API Key",
    },
    "invalid_siliconflow_api_key": {
        "en": "Invalid SiliconFlow API key",
        "zh": "无效的 SiliconFlow API Key",
    },
    "invalid_stability_image_request": {
        "en": "Invalid Stability image request",
        "zh": "无效的 Stability 图像请求",
    },
    "invalid_token": {"en": "Invalid token", "zh": "无效的令牌"},
    "invalid_tool_arguments": {"en": "Invalid tool arguments", "zh": "无效的工具参数"},
    "invalid_truncate_strategy": {
        "en": "Invalid truncate strategy",
        "zh": "无效的截断策略",
    },
    "invalid_upload_path_segment": {
        "en": "Invalid upload path segment: {field_name}",
        "zh": "无效的上传路径片段：{field_name}",
    },
    "invalid_volcengine_api_key": {
        "en": "Invalid Volcengine API key",
        "zh": "无效的 Volcengine API Key",
    },
    "invalid_webhook_token": {
        "en": "Invalid webhook token",
        "zh": "无效的 Webhook 令牌",
    },
    "kb_access_denied": {
        "en": "You don't have access to this knowledge base",
        "zh": "您无权访问此知识库",
    },
    "kb_already_shared": {
        "en": "Knowledge base already shared with this team",
        "zh": "该知识库已共享给该团队",
    },
    "kb_cannot_share_to_own_team": {
        "en": "Cannot share knowledge base to your own team",
        "zh": "不能将知识库共享给自己的团队",
    },
    "kb_created": {"en": "Knowledge base created successfully", "zh": "知识库创建成功"},
    "kb_deleted": {"en": "Knowledge base deleted successfully", "zh": "知识库删除成功"},
    "kb_embedding_dimension_mismatch": {
        "en": "The document embedding dimension does not match this knowledge base",
        "zh": "文档嵌入维度与当前知识库不匹配",
    },
    "kb_name_exists": {
        "en": "Knowledge base with this name already exists in the team",
        "zh": "该团队中已存在同名知识库",
    },
    "kb_no_results": {
        "en": "No relevant information found in the knowledge base.",
        "zh": "知识库中未找到相关信息。",
    },
    "kb_not_active": {
        "en": "This knowledge base is not active.",
        "zh": "该知识库当前不可用。",
    },
    "kb_not_found": {"en": "Knowledge base not found", "zh": "知识库未找到"},
    "kb_share_not_found": {
        "en": "Knowledge base share not found",
        "zh": "知识库共享记录不存在",
    },
    "kb_shared_successfully": {
        "en": "Knowledge base shared successfully",
        "zh": "知识库共享成功",
    },
    "kb_unshared_successfully": {
        "en": "Knowledge base sharing revoked successfully",
        "zh": "知识库共享已取消",
    },
    "kb_updated": {"en": "Knowledge base updated successfully", "zh": "知识库更新成功"},
    "kling_api_error": {"en": "Kling API error", "zh": "Kling API 错误"},
    "kling_endpoint_not_found": {
        "en": "Kling endpoint not found",
        "zh": "未找到 Kling 接口端点",
    },
    "kling_rate_limit_exceeded": {
        "en": "Kling rate limit exceeded",
        "zh": "Kling 触发速率限制",
    },
    "kling_request_timeout": {"en": "Kling request timeout", "zh": "Kling 请求超时"},
    "kling_task_missing_id": {
        "en": "Kling task did not return a task_id",
        "zh": "Kling 任务未返回 task_id",
    },
    "kling_task_not_found": {"en": "Kling task not found", "zh": "未找到 Kling 任务"},
    "kling_task_polling_timed_out": {
        "en": "Kling task polling timed out",
        "zh": "Kling 任务轮询超时",
    },
    "knowledge_base_retrieval_unavailable": {
        "en": "Knowledge base retrieval is temporarily unavailable.",
        "zh": "知识库检索暂时不可用。",
    },
    "llm_processing_failed": {"en": "LLM processing failed", "zh": "LLM 处理失败"},
    "login_successful": {"en": "Login successful", "zh": "登录成功"},
    "login_successful_change_password_required": {
        "en": "Login successful. You must change your password before continuing.",
        "zh": "登录成功。您必须先修改密码才能继续。",
    },
    "logout_successful": {"en": "Logout successful", "zh": "登出成功"},
    "luma_api_error": {"en": "Luma API error", "zh": "Luma API 错误"},
    "luma_endpoint_not_found": {
        "en": "Luma endpoint not found",
        "zh": "未找到 Luma 接口端点",
    },
    "luma_generation_missing_id": {
        "en": "Luma generation did not return an id",
        "zh": "Luma 生成任务未返回 id",
    },
    "luma_generation_not_found": {
        "en": "Luma generation not found",
        "zh": "未找到 Luma 生成任务",
    },
    "luma_generation_polling_timed_out": {
        "en": "Luma generation polling timed out",
        "zh": "Luma 生成任务轮询超时",
    },
    "luma_image_generation_missing_asset": {
        "en": "Luma image generation completed without an image asset",
        "zh": "Luma 图像生成完成后未返回图像资源",
    },
    "luma_image_generation_missing_id": {
        "en": "Luma image generation did not return an id",
        "zh": "Luma 图像生成任务未返回 id",
    },
    "luma_rate_limit_exceeded": {
        "en": "Luma rate limit exceeded",
        "zh": "Luma 触发速率限制",
    },
    "luma_request_timeout": {"en": "Luma request timeout", "zh": "Luma 请求超时"},
    "mcp_capability_unavailable": {
        "en": "MCP server does not support this capability: {capability}",
        "zh": "MCP 服务器不支持该能力：{capability}",
    },
    "mcp_connection_failed": {
        "en": "Failed to connect to MCP server",
        "zh": "连接 MCP 服务器失败",
    },
    "mcp_content_too_large": {
        "en": "MCP response exceeds the content size limit",
        "zh": "MCP 响应内容超过大小限制",
    },
    "mcp_input_required": {
        "en": "MCP server requires additional input; this request cannot continue",
        "zh": "MCP 服务器需要额外输入，当前请求无法继续",
    },
    "mcp_invalid_request": {
        "en": "The MCP request is invalid or incomplete",
        "zh": "MCP 请求无效或不完整",
    },
    "mcp_invalid_resource_uri": {
        "en": "The MCP resource URI is invalid or still contains an unexpanded template variable",
        "zh": "MCP 资源 URI 无效或仍包含未替换的模板变量",
    },
    "mcp_request_timeout": {"en": "MCP request timed out", "zh": "MCP 请求超时"},
    "mcp_server_error": {
        "en": "MCP server rejected the request",
        "zh": "MCP 服务器拒绝了请求",
    },
    "mcp_tool_execution_failed": {
        "en": "MCP tool execution failed",
        "zh": "MCP 工具执行失败",
    },
    "mcp_tool_invalid_type": {
        "en": "The tool is not an MCP server definition",
        "zh": "该工具不是 MCP 服务器定义",
    },
    "mcp_tool_missing_configuration": {
        "en": "MCP tool has no configuration: {tool_name}",
        "zh": "MCP 工具缺少配置：{tool_name}",
    },
    "mcp_tool_not_found": {
        "en": "MCP tool not found: {server_name}",
        "zh": "未找到 MCP 工具：{server_name}",
    },
    "media_provider_not_allowed_for_agent": {
        "en": "Provider '{provider}' is not allowed for this agent",
        "zh": "当前智能体不允许使用提供商“{provider}”",
    },
    "memory_embedding_failed": {
        "en": "Memory embedding failed. Check the embedding model configuration and service availability.",
        "zh": "记忆向量生成失败，请检查嵌入模型配置及服务状态。",
    },
    "memory_embedding_model_disabled": {
        "en": "The embedding model used by memory is disabled. Enable it in model settings and for your team.",
        "zh": "记忆功能使用的嵌入模型已禁用。请在模型设置及团队中启用该模型。",
    },
    "memory_embedding_model_unavailable": {
        "en": "Memory requires an embedding model. Configure a default embedding model and authorize it for your team.",
        "zh": "记忆功能需要嵌入模型。请配置默认嵌入模型，并将其授权给当前团队。",
    },
    "memory_entity_ambiguous_name": {
        "en": "Multiple memory entities have this name. Search memory and use the entity ID.",
        "zh": "多个记忆实体使用此名称，请搜索记忆并使用实体 ID。",
    },
    "memory_entity_create_failed": {
        "en": "Failed to create memory entity",
        "zh": "创建记忆实体失败",
    },
    "memory_entity_created_tool": {
        "en": "Created memory entity: {entity_name}",
        "zh": "已创建记忆实体：{entity_name}",
    },
    "memory_entity_delete_failed": {
        "en": "Failed to delete memory entity",
        "zh": "删除记忆实体失败",
    },
    "memory_entity_deleted": {
        "en": "Memory entity deleted successfully",
        "zh": "记忆实体删除成功",
    },
    "memory_entity_identifier_required": {
        "en": "Provide an entity ID or name to update memory.",
        "zh": "更新记忆时请提供实体 ID 或名称。",
    },
    "memory_entity_invalid_id": {
        "en": "The memory entity ID is invalid.",
        "zh": "记忆实体 ID 无效。",
    },
    "memory_entity_invalid_name": {
        "en": "The new entity name must be non-empty and at most 255 characters.",
        "zh": "新的实体名称不能为空，且不能超过 255 个字符。",
    },
    "memory_entity_name_conflict": {
        "en": "A memory entity of the same type already has this name.",
        "zh": "同类型的记忆实体已使用此名称。",
    },
    "memory_entity_named_not_found": {
        "en": "Entity '{entity_name}' not found",
        "zh": "未找到名为“{entity_name}”的实体",
    },
    "memory_entity_not_found": {
        "en": "Memory entity not found",
        "zh": "记忆实体未找到",
    },
    "memory_entity_update_failed": {
        "en": "Failed to update memory entity",
        "zh": "更新记忆实体失败",
    },
    "memory_entity_updated": {
        "en": "Memory entity updated successfully",
        "zh": "记忆实体更新成功",
    },
    "memory_entity_updated_tool": {
        "en": "Updated memory entity: {entity_name}",
        "zh": "已更新记忆实体：{entity_name}",
    },
    "memory_relation_create_failed": {
        "en": "Failed to create memory relation",
        "zh": "创建记忆关系失败",
    },
    "memory_relation_created_tool": {
        "en": "Created relation: {source_name} --[{relation_type}]--> {target_name}",
        "zh": "已创建关系：{source_name} --[{relation_type}]--> {target_name}",
    },
    "memory_relation_delete_failed": {
        "en": "Failed to delete memory relation",
        "zh": "删除记忆关系失败",
    },
    "memory_relation_deleted": {
        "en": "Memory relation deleted successfully",
        "zh": "记忆关系删除成功",
    },
    "memory_relation_not_found": {
        "en": "Memory relation not found",
        "zh": "记忆关系未找到",
    },
    "memory_search_empty": {
        "en": "No memories found. This might be the first conversation or the information hasn't been saved yet.",
        "zh": "未找到记忆。这可能是第一次对话，或者相关信息尚未保存。",
    },
    "memory_search_results_found": {
        "en": "Found {count} relevant memories.",
        "zh": "找到 {count} 条相关记忆。",
    },
    "memory_similar_entities_notice": {
        "en": " (Note: Similar entities exist: {similar_entities}. Consider if you meant to update one of them instead.)",
        "zh": "（注意：已存在相似实体：{similar_entities}。请确认您是否更想更新其中某个实体。）",
    },
    "memory_source_entity_not_found": {
        "en": "Source entity '{entity_name}' not found",
        "zh": "未找到源实体“{entity_name}”",
    },
    "memory_subgraph_invalid_request": {
        "en": "Invalid memory graph request",
        "zh": "无效的记忆图请求",
    },
    "memory_target_entity_not_found": {
        "en": "Target entity '{entity_name}' not found",
        "zh": "未找到目标实体“{entity_name}”",
    },
    "memory_tool_create_entity_requires_name_and_entity_type": {
        "en": "name and entity_type are required for create_memory_entity",
        "zh": "create_memory_entity 需要 name 和 entity_type 参数",
    },
    "memory_tool_create_relation_requires_fields": {
        "en": "source_entity_name, target_entity_name, and relation_type are required for create_memory_relation",
        "zh": "create_memory_relation 需要 source_entity_name、target_entity_name 和 relation_type 参数",
    },
    "memory_tool_execution_failed": {
        "en": "Memory tool execution failed",
        "zh": "Memory 工具执行失败",
    },
    "memory_tool_search_requires_query": {
        "en": "query is required for search_memory",
        "zh": "search_memory 需要 query 参数",
    },
    "memory_tool_update_entity_requires_entity_name": {
        "en": "entity_name is required for update_memory_entity",
        "zh": "update_memory_entity 需要 entity_name 参数",
    },
    "message_content_required": {
        "en": "Message content is required",
        "zh": "消息内容不能为空",
    },
    "message_deleted": {"en": "Message deleted successfully", "zh": "消息删除成功"},
    "message_not_found": {"en": "Message not found", "zh": "消息未找到"},
    "minimax_api_error": {"en": "MiniMax API error", "zh": "MiniMax API 错误"},
    "minimax_content_filtered": {
        "en": "MiniMax blocked the content",
        "zh": "MiniMax 已拦截相关内容",
    },
    "minimax_endpoint_not_found": {
        "en": "MiniMax endpoint not found",
        "zh": "未找到 MiniMax 接口端点",
    },
    "minimax_image_response_missing_output": {
        "en": "MiniMax image response did not contain generated images",
        "zh": "MiniMax 图片响应未包含生成结果",
    },
    "minimax_insufficient_balance": {
        "en": "MiniMax account balance is insufficient",
        "zh": "MiniMax 账户余额不足",
    },
    "minimax_invalid_parameter": {
        "en": "Invalid MiniMax parameter: {field}",
        "zh": "MiniMax 参数无效：{field}",
    },
    "minimax_invalid_request": {
        "en": "MiniMax rejected the request",
        "zh": "MiniMax 拒绝了该请求",
    },
    "minimax_invalid_response": {
        "en": "MiniMax returned an invalid response",
        "zh": "MiniMax 返回了无效响应",
    },
    "minimax_rate_limit_exceeded": {
        "en": "MiniMax rate limit exceeded",
        "zh": "MiniMax 触发速率限制",
    },
    "minimax_request_timeout": {
        "en": "MiniMax request timeout",
        "zh": "MiniMax 请求超时",
    },
    "minimax_task_missing_id": {
        "en": "MiniMax task did not return an id",
        "zh": "MiniMax 任务未返回 id",
    },
    "minimax_task_not_found": {
        "en": "MiniMax task not found",
        "zh": "未找到 MiniMax 任务",
    },
    "minimax_tts_invalid_audio": {
        "en": "MiniMax TTS returned invalid audio data",
        "zh": "MiniMax 语音响应包含无效音频数据",
    },
    "minimax_tts_response_missing_output": {
        "en": "MiniMax TTS response did not contain audio",
        "zh": "MiniMax 语音响应未包含音频",
    },
    "minimax_video_generation_failed": {
        "en": "MiniMax video generation failed",
        "zh": "MiniMax 视频生成失败",
    },
    "minimax_video_response_missing_output": {
        "en": "MiniMax video task completed without video output",
        "zh": "MiniMax 视频任务已完成，但未返回视频结果",
    },
    "missing_user_id": {
        "en": "Missing user ID from SSO provider",
        "zh": "SSO 提供商未返回用户 ID",
    },
    "model_already_exists": {
        "en": "Model with this provider and model ID already exists",
        "zh": "该供应商的模型 ID 已存在",
    },
    "model_api_key_required": {
        "en": "API key is required to test connection",
        "zh": "测试连接需要 API Key",
    },
    "model_call_failed": {"en": "Model call failed", "zh": "模型调用失败"},
    "model_created": {"en": "Model created successfully", "zh": "模型创建成功"},
    "model_deleted": {"en": "Model deleted successfully", "zh": "模型删除成功"},
    "model_disabled": {"en": "Model is disabled", "zh": "模型已被禁用"},
    "model_discovery_api_key_required": {
        "en": "API key is required to fetch the model list",
        "zh": "获取模型列表需要 API Key",
    },
    "model_discovery_base_url_invalid": {
        "en": "Enter an absolute HTTP or HTTPS API base URL",
        "zh": "请输入有效的 HTTP 或 HTTPS API 地址",
    },
    "model_discovery_failed": {
        "en": "Could not fetch the model list. Check the API URL, API key, and provider compatibility.",
        "zh": "无法获取模型列表。请检查 API 地址、API Key 和供应商兼容性。",
    },
    "model_discovery_not_supported": {
        "en": "This provider does not support remote model discovery",
        "zh": "该供应商不支持在线获取模型列表",
    },
    "model_discovery_success": {
        "en": "Discovered {count} models",
        "zh": "已获取 {count} 个模型",
    },
    "model_endpoint_allowlist_description": {
        "en": "Allowed model endpoint Origins",
        "zh": "允许使用的模型端点 Origin",
    },
    "model_endpoint_allowlist_invalid": {
        "en": "Enter a valid list of HTTP or HTTPS model endpoint Origins",
        "zh": "请输入有效的 HTTP 或 HTTPS 模型端点 Origin 列表",
    },
    "model_endpoint_base_url_invalid": {
        "en": "Enter a valid HTTP or HTTPS model Base URL",
        "zh": "请输入有效的 HTTP 或 HTTPS 模型 Base URL",
    },
    "model_endpoint_not_allowlisted": {
        "en": "This model endpoint is not allowlisted. Add its Origin in Site Settings > Security.",
        "zh": "该模型端点不在白名单中。请前往“站点设置 > 安全”添加对应 Origin。",
    },
    "model_not_authorized": {
        "en": "Model is not authorized for this team",
        "zh": "该模型未被授权给此团队",
    },
    "model_not_found": {"en": "Model not found", "zh": "模型未找到"},
    "model_quota_exceeded": {"en": "Model quota exceeded", "zh": "模型配额已用尽"},
    "model_service_request_failed": {
        "en": "Model service request failed: {message}",
        "zh": "模型服务请求失败：{message}",
    },
    "model_set_default": {
        "en": "Model set as default successfully",
        "zh": "已设为默认模型",
    },
    "model_test_chat_response_incompatible": {
        "en": "The provider returned an incompatible chat response. Verify the selected provider and that the Base URL exposes a compatible chat-completions endpoint.",
        "zh": "供应商返回的对话响应格式不兼容。请确认选择的供应商正确，并检查 Base URL 是否提供兼容的 chat-completions 接口。",
    },
    "model_test_connection_failed_check_base_url": {
        "en": "Connection failed, check base URL",
        "zh": "连接失败，请检查 Base URL",
    },
    "model_test_connection_successful": {
        "en": "Connection successful",
        "zh": "连接成功",
    },
    "model_test_connection_timeout": {"en": "Connection timeout", "zh": "连接超时"},
    "model_test_embedding_response_incompatible": {
        "en": "The embedding API response format is incompatible with OpenAI",
        "zh": "Embedding API 返回格式与 OpenAI 不兼容",
    },
    "model_test_empty_decision_result": {
        "en": "The decision model returned no answers",
        "zh": "决策模型未返回任何答案",
    },
    "model_test_empty_embedding_result": {
        "en": "The embedding model returned an empty result",
        "zh": "Embedding 模型返回了空结果",
    },
    "model_test_empty_ocr_result": {
        "en": "The OCR model returned no pages",
        "zh": "OCR 模型未返回任何页面",
    },
    "model_test_empty_rerank_result": {
        "en": "The rerank model returned an empty result",
        "zh": "Rerank 模型返回了空结果",
    },
    "model_test_empty_response": {
        "en": "The model returned an empty response",
        "zh": "模型返回了空响应",
    },
    "model_test_failed": {
        "en": "Connection test failed for {provider}/{model} ({model_type}): {error}",
        "zh": "{provider}/{model}（{model_type}）连接测试失败：{error}",
    },
    "model_test_invalid_api_key": {"en": "Invalid API key", "zh": "API Key 无效"},
    "model_test_model_not_accessible": {
        "en": "Model not found or not accessible",
        "zh": "模型未找到或不可访问",
    },
    "model_test_pending": {
        "en": "Connection test pending implementation",
        "zh": "连接测试功能待实现",
    },
    "model_test_provider_error_details": {
        "en": "Provider error: {error}. Check the provider configuration and request parameters.",
        "zh": "供应商返回错误：{error}。请检查供应商配置和请求参数。",
    },
    "model_test_rate_limit_but_valid": {
        "en": "Rate limit exceeded, but API key is valid",
        "zh": "触发了速率限制，但 API Key 有效",
    },
    "model_test_rate_limited": {
        "en": "The provider rate limit was exceeded. Retry later or increase the provider quota.",
        "zh": "供应商触发了速率限制。请稍后重试或提升供应商配额。",
    },
    "model_test_success": {"en": "Connection test successful", "zh": "连接测试成功"},
    "model_test_unexpected_error": {
        "en": "The provider returned an unexpected error. Check the provider configuration and server logs.",
        "zh": "供应商返回了未知错误。请检查供应商配置和服务器日志。",
    },
    "model_type_mismatch": {
        "en": "Model {model_name} is not a {model_type} model",
        "zh": "模型 {model_name} 不是 {model_type} 类型",
    },
    "model_type_not_supported": {
        "en": "Model type is not supported",
        "zh": "不支持的模型类型",
    },
    "model_updated": {"en": "Model updated successfully", "zh": "模型更新成功"},
    "model_vision_not_supported": {
        "en": "Model does not support vision",
        "zh": "模型不支持视觉能力",
    },
    "no_audio_data_provided": {"en": "No audio data provided", "zh": "未提供音频数据"},
    "no_changes": {"en": "No changes", "zh": "无变更"},
    "no_chat_model_available": {
        "en": "No chat model available",
        "zh": "暂无可用聊天模型",
    },
    "no_chunks_to_embed": {"en": "No chunks to embed", "zh": "没有可嵌入的分块"},
    "no_enabled_video_model_configured": {
        "en": "No enabled video model configured",
        "zh": "未配置可用的视频模型",
    },
    "no_failed_chunks": {
        "en": "No failed chunks to retry",
        "zh": "没有失败的分块需要重试",
    },
    "no_user_message_found": {
        "en": "No user message found for regeneration",
        "zh": "未找到可用于重新生成的用户消息",
    },
    "no_users_found": {"en": "No users found", "zh": "未找到用户"},
    "no_users_selected": {"en": "No users selected", "zh": "未选择用户"},
    "node_label_start": {"en": "Start", "zh": "开始"},
    "node_not_found_in_execution_plan": {
        "en": "Node not found in execution plan",
        "zh": "执行计划中未找到该节点",
    },
    "node_type_agent": {"en": "Agent", "zh": "Agent"},
    "node_type_answer": {"en": "Answer", "zh": "回复"},
    "node_type_code": {"en": "Code Execution", "zh": "代码执行"},
    "node_type_condition": {"en": "Condition", "zh": "条件分支"},
    "node_type_decision": {"en": "Decision", "zh": "决策"},
    "node_type_end": {"en": "End", "zh": "结束"},
    "node_type_http_request": {"en": "HTTP Request", "zh": "HTTP 请求"},
    "node_type_iteration": {"en": "Iteration", "zh": "迭代"},
    "node_type_llm": {"en": "LLM", "zh": "LLM"},
    "node_type_parameter_extractor": {"en": "Parameter Extractor", "zh": "参数提取"},
    "node_type_pause": {"en": "Pause", "zh": "暂停"},
    "node_type_question_classifier": {"en": "Question Classifier", "zh": "问题分类"},
    "node_type_sub_workflow": {"en": "Sub Workflow", "zh": "子工作流"},
    "node_type_tool": {"en": "Tool", "zh": "工具"},
    "node_type_trigger": {"en": "Trigger", "zh": "触发器"},
    "node_type_user_input": {"en": "Start", "zh": "开始"},
    "node_type_variable_aggregator": {"en": "Variable Aggregator", "zh": "变量聚合"},
    "node_type_variable_assignment": {"en": "Variable Assignment", "zh": "变量赋值"},
    "not_authenticated": {"en": "Not authenticated", "zh": "未登录"},
    "not_found": {"en": "Resource not found", "zh": "资源未找到"},
    "not_team_member": {
        "en": "You are not a member of this team",
        "zh": "您不是该团队成员",
    },
    "notification_action_open": {"en": "Open in Clouisle", "zh": "前往处理"},
    "notification_action_open_document": {"en": "Open document", "zh": "打开文档"},
    "notification_created": {
        "en": "Notification created successfully",
        "zh": "通知创建成功",
    },
    "notification_creation_failed": {
        "en": "Failed to create notification",
        "zh": "创建通知失败",
    },
    "notification_deleted": {
        "en": "Notification deleted successfully",
        "zh": "通知删除成功",
    },
    "notification_delivery_failed": {
        "en": "Notification delivery failed",
        "zh": "通知发送失败",
    },
    "notification_delivery_partial_success": {
        "en": "Partially delivered: {success_count}/{total_count} recipients succeeded",
        "zh": "部分发送成功：{success_count}/{total_count} 个接收方发送成功",
    },
    "notification_not_found": {"en": "Notification not found", "zh": "通知不存在"},
    "notification_read_updated": {
        "en": "Notification read status updated",
        "zh": "通知已读状态已更新",
    },
    "notification_scope_requires_team": {
        "en": "Team scope requires team_id",
        "zh": "团队范围必须提供 team_id",
    },
    "notification_scope_requires_user": {
        "en": "User scope requires user_id",
        "zh": "个人范围必须提供 user_id",
    },
    "notifications_created": {
        "en": "Notifications created successfully",
        "zh": "通知批量创建成功",
    },
    "notify_account_locked_content": {
        "en": "Your account has been locked due to too many failed login attempts. It will be unlocked in {lockout_minutes} minutes.",
        "zh": "由于登录失败次数过多，您的账户已被锁定。将在 {lockout_minutes} 分钟后解锁。",
    },
    "notify_account_locked_title": {"en": "Account locked", "zh": "账户已锁定"},
    "notify_agent_published_content": {
        "en": "Agent **{agent_name}** has been published and is now available for use.",
        "zh": "Agent **{agent_name}** 已发布，现在可以使用了。",
    },
    "notify_agent_published_title": {"en": "Agent published", "zh": "Agent 已发布"},
    "notify_agent_unpublished_content": {
        "en": "Agent **{agent_name}** has been unpublished.",
        "zh": "Agent **{agent_name}** 已下线。",
    },
    "notify_agent_unpublished_title": {"en": "Agent unpublished", "zh": "Agent 已下线"},
    "notify_apikey_expired_content": {
        "en": "Your API Key **{key_name}** ({key_prefix}...) has expired and is no longer valid. Please create a new API Key if needed.",
        "zh": "您的 API 密钥 **{key_name}** ({key_prefix}...) 已过期，无法继续使用。如需使用请创建新的 API 密钥。",
    },
    "notify_apikey_expired_title": {"en": "API Key expired", "zh": "API 密钥已过期"},
    "notify_apikey_expiring_content": {
        "en": "Your API Key **{key_name}** ({key_prefix}...) will expire in {days} days. Please renew it to avoid service interruption.",
        "zh": "您的 API 密钥 **{key_name}** ({key_prefix}...) 将在 {days} 天后过期。请及时续期以避免服务中断。",
    },
    "notify_apikey_expiring_title": {
        "en": "API Key expiring soon",
        "zh": "API 密钥即将过期",
    },
    "notify_document_mention_content": {
        "en": "You were mentioned in a document.\n\nOpen the document to view the conversation.",
        "zh": "有人在文档中提到了您。\n\n打开文档查看相关内容。",
    },
    "notify_document_mention_detail": {
        "en": "{actor} mentioned you in “{document}”:\n\n“{excerpt}”\n\nOpen the document to view it.",
        "zh": "{actor} 在《{document}》中提到了您：\n\n“{excerpt}”\n\n打开文档查看相关内容。",
    },
    "notify_document_mention_someone": {"en": "Someone", "zh": "有人"},
    "notify_document_mention_title": {
        "en": "New document mention",
        "zh": "新的文档提及",
    },
    "notify_document_mention_where": {
        "en": "{actor} mentioned you in “{document}”.\n\nOpen the document to view it.",
        "zh": "{actor} 在《{document}》中提到了您。\n\n打开文档查看相关内容。",
    },
    "notify_kb_batch_failed_content": {
        "en": "Batch document processing in knowledge base **{kb_name}** failed for all {count} document(s).",
        "zh": "知识库 **{kb_name}** 中的批量文档处理均失败，共 {count} 个文档未能完成索引。",
    },
    "notify_kb_batch_indexed_content": {
        "en": "Batch documents in knowledge base **{kb_name}** have been indexed successfully, with a total of {count} document(s) processed.",
        "zh": "知识库 **{kb_name}** 中的批量文档已成功索引，共处理完成 {count} 个文档。",
    },
    "notify_kb_batch_partial_content": {
        "en": "Batch processing in knowledge base **{kb_name}** finished: {total} document(s) in total ({success} succeeded, {failed} failed).",
        "zh": "知识库 **{kb_name}** 批量处理完成：共 {total} 个文档，其中 {success} 个成功，{failed} 个失败。",
    },
    "notify_kb_doc_failed_content": {
        "en": "Document **{doc_name}** in knowledge base **{kb_name}** failed to index. Error: {error}",
        "zh": "知识库 **{kb_name}** 中的文档 **{doc_name}** 索引失败。错误：{error}",
    },
    "notify_kb_doc_failed_title": {
        "en": "Document indexing failed",
        "zh": "文档索引失败",
    },
    "notify_kb_doc_indexed_content": {
        "en": "Document **{doc_name}** in knowledge base **{kb_name}** has been indexed successfully. Chunks: {chunk_count}, Tokens: {token_count}.",
        "zh": "知识库 **{kb_name}** 中的文档 **{doc_name}** 已成功索引。分块数：{chunk_count}，Token 数：{token_count}。",
    },
    "notify_kb_doc_indexed_title": {
        "en": "Document indexed successfully",
        "zh": "文档索引成功",
    },
    "notify_login_anomaly_content": {
        "en": "A login to your account was detected from an unusual location or device.\n\n- **IP Address**: {ip_address}\n- **Time**: {login_time}\n- **User Agent**: {user_agent}\n\nIf this was not you, please change your password immediately.",
        "zh": "检测到您的账户从异常位置或设备登录。\n\n- **IP 地址**: {ip_address}\n- **时间**: {login_time}\n- **设备信息**: {user_agent}\n\n如果这不是您本人的操作，请立即修改密码。",
    },
    "notify_login_anomaly_title": {
        "en": "Unusual login detected",
        "zh": "检测到异常登录",
    },
    "notify_password_changed_content": {
        "en": "Your password has been changed successfully. If you did not make this change, please contact the administrator immediately.",
        "zh": "您的密码已成功修改。如果这不是您本人的操作，请立即联系管理员。",
    },
    "notify_password_changed_title": {"en": "Password changed", "zh": "密码已修改"},
    "notify_password_expired_content": {
        "en": "Your password has expired. You must change it before you can log in again.",
        "zh": "您的密码已过期，您必须修改密码才能再次登录。",
    },
    "notify_password_expired_title": {"en": "Password Expired", "zh": "密码已过期"},
    "notify_password_expiring_content": {
        "en": "Your password will expire in {days} days. Please change it to avoid account lockout.",
        "zh": "您的密码将在 {days} 天后过期，请及时修改以避免账户锁定。",
    },
    "notify_password_expiring_title": {
        "en": "Password Expiring Soon",
        "zh": "密码即将过期",
    },
    "notify_password_force_change_content": {
        "en": "You are required to change your password. Please log in and update your password.",
        "zh": "您需要修改密码，请登录并更新您的密码。",
    },
    "notify_password_force_change_title": {
        "en": "Password Change Required",
        "zh": "需要修改密码",
    },
    "notify_team_member_added_content": {
        "en": "You have been added to team **{team_name}** by **{operator}** with role **{role}**.",
        "zh": "您已被 **{operator}** 添加到团队 **{team_name}**，角色为 **{role}**。",
    },
    "notify_team_member_added_team_content": {
        "en": "**{username}** has joined the team with role **{role}**.",
        "zh": "**{username}** 已加入团队，角色为 **{role}**。",
    },
    "notify_team_member_added_team_title": {
        "en": "New member joined",
        "zh": "新成员加入",
    },
    "notify_team_member_added_title": {
        "en": "You have joined a team",
        "zh": "您已加入团队",
    },
    "notify_team_member_removed_content": {
        "en": "You have been removed from team **{team_name}**.",
        "zh": "您已被从团队 **{team_name}** 中移除。",
    },
    "notify_team_member_removed_team_content": {
        "en": "**{username}** has left the team.",
        "zh": "**{username}** 已离开团队。",
    },
    "notify_team_member_removed_team_title": {"en": "Member left", "zh": "成员离开"},
    "notify_team_member_removed_title": {
        "en": "You have left the team",
        "zh": "您已离开团队",
    },
    "notify_team_model_granted_content": {
        "en": "Model **{model_name}** has been authorized for your team **{team_name}**.",
        "zh": "模型 **{model_name}** 已授权给团队 **{team_name}**。",
    },
    "notify_team_model_granted_title": {"en": "Model authorized", "zh": "模型已授权"},
    "notify_team_model_revoked_content": {
        "en": "Model **{model_name}** authorization has been revoked from your team **{team_name}**.",
        "zh": "团队 **{team_name}** 的模型 **{model_name}** 授权已被撤销。",
    },
    "notify_team_model_revoked_title": {
        "en": "Model authorization revoked",
        "zh": "模型授权已撤销",
    },
    "notify_team_ownership_received_content": {
        "en": "You have received ownership of team **{team_name}** from **{old_owner}**.",
        "zh": "您已从 **{old_owner}** 处获得团队 **{team_name}** 的所有权。",
    },
    "notify_team_ownership_received_title": {
        "en": "Team ownership received",
        "zh": "获得团队所有权",
    },
    "notify_team_ownership_transferred_content": {
        "en": "You have transferred ownership of team **{team_name}** to **{new_owner}**.",
        "zh": "您已将团队 **{team_name}** 的所有权转让给 **{new_owner}**。",
    },
    "notify_team_ownership_transferred_title": {
        "en": "Team ownership transferred",
        "zh": "团队所有权已转让",
    },
    "notify_team_role_changed_content": {
        "en": "Your role in team **{team_name}** has been changed from **{old_role}** to **{new_role}**.",
        "zh": "您在团队 **{team_name}** 中的角色已从 **{old_role}** 变更为 **{new_role}**。",
    },
    "notify_team_role_changed_title": {"en": "Team role changed", "zh": "团队角色变更"},
    "notify_tool_approval_pending_content": {
        "en": "**{tool_name}** is waiting for your approval before it runs.",
        "zh": "**{tool_name}** 正在等待你批准后执行。",
    },
    "notify_tool_approval_pending_title": {
        "en": "Tool approval requested",
        "zh": "工具待审批",
    },
    "notify_user_activated_content": {
        "en": "Your account has been activated by the administrator. You can now use the system.",
        "zh": "您的账户已被管理员激活，现在可以正常使用系统了。",
    },
    "notify_user_activated_title": {"en": "Account activated", "zh": "账户已激活"},
    "notify_user_deactivated_content": {
        "en": "Your account has been deactivated by the administrator. Please contact the administrator if you have any questions.",
        "zh": "您的账户已被管理员停用，如有疑问请联系管理员。",
    },
    "notify_user_deactivated_title": {"en": "Account deactivated", "zh": "账户已停用"},
    "notify_user_password_reset_content": {
        "en": "Your password has been reset by the administrator. Please log in with your new password.",
        "zh": "您的密码已被管理员重置，请使用新密码登录。",
    },
    "notify_user_password_reset_title": {"en": "Password reset", "zh": "密码已重置"},
    "notify_user_pending_approval_content": {
        "en": "A new user **{username}** ({email}) has registered and is pending approval.",
        "zh": "新用户 **{username}** ({email}) 已注册，等待审批。",
    },
    "notify_user_pending_approval_title": {
        "en": "New user pending approval",
        "zh": "新用户待审批",
    },
    "notify_workflow_approval_pending_content": {
        "en": "Workflow **{workflow_name}** is waiting for approval at node **{node_name}**.",
        "zh": "工作流 **{workflow_name}** 在节点 **{node_name}** 等待审批。",
    },
    "notify_workflow_approval_pending_title": {
        "en": "Workflow approval requested",
        "zh": "工作流待审批",
    },
    "notify_workflow_input_pending_content": {
        "en": "Workflow **{workflow_name}** is waiting for input at node **{node_name}**.",
        "zh": "工作流 **{workflow_name}** 在节点 **{node_name}** 等待输入。",
    },
    "notify_workflow_input_pending_title": {
        "en": "Workflow input requested",
        "zh": "工作流待输入",
    },
    "notify_workflow_pause_pending_content": {
        "en": "Workflow **{workflow_name}** is waiting for input at node **{node_name}**.",
        "zh": "工作流 **{workflow_name}** 在节点 **{node_name}** 等待处理。",
    },
    "notify_workflow_pause_pending_title": {
        "en": "Workflow waiting for review",
        "zh": "工作流等待处理",
    },
    "notify_workflow_run_failed_content": {
        "en": "Workflow **{workflow_name}** has failed. Error: {error}",
        "zh": "工作流 **{workflow_name}** 运行失败。错误：{error}",
    },
    "notify_workflow_run_failed_title": {
        "en": "Workflow run failed",
        "zh": "工作流运行失败",
    },
    "notify_workflow_run_success_content": {
        "en": "Workflow **{workflow_name}** has completed successfully. Duration: {duration}ms, Nodes executed: {node_count}.",
        "zh": "工作流 **{workflow_name}** 已成功完成。耗时：{duration}ms，执行节点数：{node_count}。",
    },
    "notify_workflow_run_success_title": {
        "en": "Workflow run completed",
        "zh": "工作流运行完成",
    },
    "oauth_callback_failed": {
        "en": "OAuth authorization failed",
        "zh": "OAuth 授权失败",
    },
    "oauth_client_registration_failed": {
        "en": "OAuth client registration failed",
        "zh": "OAuth 客户端自动注册失败",
    },
    "oauth_client_registration_required": {
        "en": "No OAuth client is registered and automatic registration is unavailable",
        "zh": "未注册 OAuth 客户端，且无法自动注册",
    },
    "oauth_client_secret_required": {
        "en": "An OAuth client secret is required; contact a tool administrator",
        "zh": "需要 OAuth 客户端密钥，请联系工具管理员配置",
    },
    "oauth_configuration_invalid": {
        "en": "OAuth provider configuration is invalid",
        "zh": "OAuth 提供方配置无效",
    },
    "oauth_discovery_failed": {
        "en": "OAuth provider discovery failed",
        "zh": "OAuth 提供方发现失败",
    },
    "oauth_exchange_failed": {
        "en": "OAuth authorization could not be completed",
        "zh": "OAuth 授权未能完成",
    },
    "oauth_expired": {
        "en": "OAuth request expired; start a new authorization",
        "zh": "OAuth 请求已过期，请重新发起",
    },
    "oauth_not_supported": {
        "en": "This tool does not support OAuth",
        "zh": "该工具不支持 OAuth",
    },
    "oauth_pkce_unsupported": {
        "en": "OAuth provider does not support PKCE S256",
        "zh": "OAuth 提供方不支持 PKCE S256",
    },
    "oauth_provider_error": {
        "en": "OAuth provider returned an error",
        "zh": "OAuth 提供方返回错误",
    },
    "oauth_reauth_required": {
        "en": "This connection must be authorized again",
        "zh": "该连接需要重新授权",
    },
    "oauth_refresh_failed": {
        "en": "OAuth token refresh failed",
        "zh": "OAuth 令牌刷新失败",
    },
    "oauth_scope_escalation": {
        "en": "OAuth provider returned scopes beyond the authorized set",
        "zh": "OAuth 提供方返回的权限范围超出已授权范围",
    },
    "oauth_state_invalid": {
        "en": "OAuth request is invalid or was already used",
        "zh": "OAuth 请求无效或已被使用",
    },
    "oauth_version_conflict": {
        "en": "The connection changed after authorization started; try again",
        "zh": "连接在授权开始后已变更，请重试",
    },
    "operation_not_permitted": {
        "en": "Operation not permitted. Required: {permission}",
        "zh": "操作不允许。需要权限：{permission}",
    },
    "orchestration_waiting_agent_hint": {
        "en": "This agent run is waiting for user answer or tool approval. Open run_url in the conversation UI to respond.",
        "zh": "该智能体运行正在等待用户回答或工具审批，请打开 run_url 在对话界面中处理。",
    },
    "orchestration_waiting_agent_mediated_hint": {
        "en": "This sub-agent run asked a question that is being handled by the Bot mediation layer. Do not ask the user to visit run_url.",
        "zh": "该子智能体正在等待回答，已由协屿 Bot 代理层统一接管处理，不要要求用户跳转 run_url。",
    },
    "orchestration_waiting_workflow_hint": {
        "en": "This workflow run is waiting for human approval or input. Open run_url to approve, reject, or submit inputs.",
        "zh": "该工作流运行正在等待人工审批或输入，请打开 run_url 在界面中批准、驳回或提交输入。",
    },
    "owner_cannot_leave": {
        "en": "Team owner cannot leave. Transfer ownership first or delete the team",
        "zh": "团队所有者不能离开，请先转让所有权或删除团队",
    },
    "ownership_transferred": {
        "en": "Team ownership transferred successfully",
        "zh": "团队所有权转让成功",
    },
    "password_changed": {"en": "Password changed successfully", "zh": "密码修改成功"},
    "password_expired": {
        "en": "Your password has expired. Please change your password to continue.",
        "zh": "您的密码已过期，请修改密码后继续。",
    },
    "password_expiring_soon": {
        "en": "Your password will expire in {days} days. Please change it soon.",
        "zh": "您的密码将在 {days} 天后过期，请尽快修改。",
    },
    "password_login_disabled": {
        "en": "Password login is disabled. Please use SSO to sign in.",
        "zh": "密码登录已禁用。请使用 SSO 登录。",
    },
    "password_min_age_not_met": {
        "en": "Password was changed recently. You can change it again in {days} days.",
        "zh": "密码最近已修改，您可以在 {days} 天后再次修改。",
    },
    "password_recently_used": {
        "en": "This password was recently used. Please choose a different password.",
        "zh": "此密码最近已使用过，请选择其他密码。",
    },
    "password_reset_success": {
        "en": "Password has been reset successfully",
        "zh": "密码重置成功",
    },
    "password_too_short": {
        "en": "Password must be at least 6 characters",
        "zh": "密码长度至少为 6 个字符",
    },
    "password_too_weak": {
        "en": "Password does not meet security requirements",
        "zh": "密码不符合安全要求",
    },
    "password_validation_failed": {
        "en": "Password validation failed",
        "zh": "密码验证失败",
    },
    "pending_approval_user": {
        "en": "Your account is pending admin approval",
        "zh": "您的账户正在等待管理员审核",
    },
    "pending_interaction_mismatch": {
        "en": "Tool call does not match the pending interaction",
        "zh": "工具调用与当前等待的交互不匹配",
    },
    "pending_questions_invalid": {
        "en": "Pending questions are invalid",
        "zh": "等待确认的问题无效",
    },
    "permission_code_exists": {
        "en": "Permission code already exists",
        "zh": "权限代码已存在",
    },
    "permission_code_not_found": {
        "en": "Permission '{code}' not found",
        "zh": "权限 '{code}' 未找到",
    },
    "permission_created": {
        "en": "Permission created successfully",
        "zh": "权限创建成功",
    },
    "permission_deleted": {
        "en": "Permission deleted successfully",
        "zh": "权限删除成功",
    },
    "permission_denied": {"en": "Permission denied", "zh": "权限被拒绝"},
    "permission_not_found": {"en": "Permission not found", "zh": "权限未找到"},
    "permission_updated": {
        "en": "Permission updated successfully",
        "zh": "权限更新成功",
    },
    "permission_with_code_exists": {
        "en": "Permission with this code already exists",
        "zh": "该权限代码已存在",
    },
    "pika_api_error": {"en": "Pika API error", "zh": "Pika API 错误"},
    "pika_endpoint_not_found": {
        "en": "Pika endpoint not found",
        "zh": "未找到 Pika 接口端点",
    },
    "pika_generation_missing_id": {
        "en": "Pika generation did not return an id",
        "zh": "Pika 生成任务未返回 id",
    },
    "pika_generation_not_found": {
        "en": "Pika generation not found",
        "zh": "未找到 Pika 生成任务",
    },
    "pika_generation_polling_timed_out": {
        "en": "Pika generation polling timed out",
        "zh": "Pika 生成任务轮询超时",
    },
    "pika_rate_limit_exceeded": {
        "en": "Pika rate limit exceeded",
        "zh": "Pika 触发速率限制",
    },
    "pika_request_timeout": {"en": "Pika request timeout", "zh": "Pika 请求超时"},
    "private_kb_cannot_be_shared": {
        "en": "Private knowledge bases cannot be shared.",
        "zh": "私有知识库无法共享。",
    },
    "private_tool_cannot_be_shared": {
        "en": "Private tools cannot be shared.",
        "zh": "私有工具无法共享。",
    },
    "profile_updated": {"en": "Profile updated successfully", "zh": "个人资料更新成功"},
    "project_access_denied": {
        "en": "You don't have access to this project",
        "zh": "您无权访问此项目",
    },
    "project_agent_added": {"en": "Project agents updated", "zh": "项目智能体已更新"},
    "project_agent_not_available": {
        "en": "This agent is not available in the project team",
        "zh": "该智能体在当前团队中不可用",
    },
    "project_agent_not_found": {
        "en": "Project agent not found",
        "zh": "项目智能体未找到",
    },
    "project_agent_removed": {"en": "Project agent removed", "zh": "项目智能体已移除"},
    "project_agent_snapshot_too_large": {
        "en": "This document is too large to send to an agent as one fixed snapshot",
        "zh": "该文档过大，无法作为固定快照发送给智能体",
    },
    "project_agent_task_conflict": {
        "en": "This operation id was already used with different task content",
        "zh": "该操作 ID 已被用于不同的任务内容",
    },
    "project_agent_task_lease_lost": {
        "en": "The recovery lease for this result block is no longer yours",
        "zh": "该结果块的恢复租约已不属于你",
    },
    "project_agent_task_not_found": {
        "en": "Document agent task not found",
        "zh": "文档智能体任务未找到",
    },
    "project_agent_task_result_duplicate": {
        "en": "The document contains more than one result block for this agent task",
        "zh": "文档中存在多个属于该智能体任务的结果块",
    },
    "project_agent_task_result_missing": {
        "en": "The document does not contain this agent result block yet",
        "zh": "文档中尚不存在该智能体结果块",
    },
    "project_asset_deleted": {"en": "Asset moved to trash", "zh": "文件已移入回收站"},
    "project_asset_not_found": {"en": "Asset not found", "zh": "资产未找到"},
    "project_asset_purged": {"en": "Asset permanently deleted", "zh": "文件已永久删除"},
    "project_asset_restored": {"en": "Asset restored", "zh": "文件已恢复"},
    "project_conflict": {
        "en": "Project was updated by another user. Please refresh and try again.",
        "zh": "项目已被其他成员更新，请刷新后重试。",
    },
    "project_created": {"en": "Project created successfully", "zh": "项目创建成功"},
    "project_deleted": {"en": "Project deleted successfully", "zh": "项目删除成功"},
    "project_document_conflict": {
        "en": "The document snapshot contains agent task blocks that cannot be verified",
        "zh": "文档快照包含无法验证的智能体任务块",
    },
    "project_document_created": {"en": "Document created", "zh": "文档已创建"},
    "project_document_deleted": {
        "en": "Document moved to trash",
        "zh": "文档已移入回收站",
    },
    "project_document_not_found": {"en": "Document not found", "zh": "文档未找到"},
    "project_document_not_ready": {
        "en": "Document collaboration is starting. Retry in a moment.",
        "zh": "文档协作正在初始化，请稍后重试",
    },
    "project_document_purged": {
        "en": "Document permanently deleted",
        "zh": "文档已永久删除",
    },
    "project_document_restored": {"en": "Document restored", "zh": "文档已恢复"},
    "project_document_too_large": {
        "en": "Document content is too large",
        "zh": "文档内容过大",
    },
    "project_document_updated": {"en": "Document saved", "zh": "文档已保存"},
    "project_document_version_conflict": {
        "en": "Document was modified concurrently; re-read before editing",
        "zh": "文档已被协作者并发修改，请重新读取后再编辑",
    },
    "project_folder_created": {"en": "Folder created", "zh": "文件夹已创建"},
    "project_folder_deleted": {
        "en": "Folder moved to trash",
        "zh": "文件夹已移入回收站",
    },
    "project_folder_depth_exceeded": {
        "en": "Folder depth limit exceeded",
        "zh": "文件夹层级超出限制",
    },
    "project_folder_move_invalid": {
        "en": "Cannot move a folder into itself or one of its descendants",
        "zh": "不能把文件夹移动到自身或其子文件夹下",
    },
    "project_folder_name_exists": {
        "en": "A folder with this name already exists",
        "zh": "同级已存在同名文件夹",
    },
    "project_folder_not_empty": {"en": "Folder is not empty", "zh": "文件夹不为空"},
    "project_folder_not_found": {"en": "Folder not found", "zh": "文件夹未找到"},
    "project_folder_purged": {
        "en": "Folder permanently deleted",
        "zh": "文件夹已永久删除",
    },
    "project_folder_restored": {"en": "Folder restored", "zh": "文件夹已恢复"},
    "project_folder_updated": {"en": "Folder updated", "zh": "文件夹已更新"},
    "project_history_archive_unavailable": {
        "en": "Document history archive is unavailable; no events were omitted",
        "zh": "文档历史归档暂不可用，未省略任何记录",
    },
    "project_history_invalid": {
        "en": "Invalid document history request",
        "zh": "文档历史请求无效",
    },
    "project_history_session_not_found": {
        "en": "Editing session not found or not owned by the current user",
        "zh": "编辑会话不存在或不属于当前用户",
    },
    "project_last_owner_required": {
        "en": "A project must keep at least one owner",
        "zh": "项目至少需要保留一名所有者",
    },
    "project_member_added": {"en": "Project members updated", "zh": "项目成员已更新"},
    "project_member_not_found": {
        "en": "Project member not found",
        "zh": "项目成员未找到",
    },
    "project_member_not_in_team": {
        "en": "User is not a member of the project team",
        "zh": "该用户不是当前团队成员",
    },
    "project_member_removed": {"en": "Project member removed", "zh": "项目成员已移除"},
    "project_member_updated": {
        "en": "Project member role updated",
        "zh": "项目成员角色已更新",
    },
    "project_mention_notification_not_durable": {
        "en": "Mention notification is not durable yet",
        "zh": "提及通知尚未持久化",
    },
    "project_mention_notification_not_found": {
        "en": "Mention notification not found",
        "zh": "提及通知未找到",
    },
    "project_not_found": {"en": "Project not found", "zh": "项目未找到"},
    "project_updated": {"en": "Project updated successfully", "zh": "项目更新成功"},
    "project_version_not_found": {
        "en": "Document version not found",
        "zh": "文档版本未找到",
    },
    "query_parameter_required": {
        "en": "Query parameter is required",
        "zh": "缺少 query 参数",
    },
    "rag_search_failed": {"en": "Knowledge base search failed", "zh": "知识库检索失败"},
    "rate_limit_exceeded": {"en": "Rate limit exceeded", "zh": "触发速率限制"},
    "rate_limited": {
        "en": "Rate limit exceeded. Please try again later.",
        "zh": "请求过于频繁，请稍后再试。",
    },
    "registration_disabled": {
        "en": "Registration is currently disabled",
        "zh": "注册功能已关闭",
    },
    "registration_pending_approval": {
        "en": "Registration successful. Your account is pending admin approval.",
        "zh": "注册成功。您的账户正在等待管理员审核。",
    },
    "registration_pending_verification": {
        "en": "Registration successful. Please verify your email to activate your account.",
        "zh": "注册成功。请验证您的邮箱以激活账户。",
    },
    "registration_successful": {"en": "Registration successful", "zh": "注册成功"},
    "registration_successful_superadmin": {
        "en": "Registration successful. You are the first user and have been promoted to Super Admin!",
        "zh": "注册成功。您是第一个用户，已被提升为超级管理员！",
    },
    "request_timeout": {"en": "Request timeout", "zh": "请求超时"},
    "require_superadmin_sso": {
        "en": "At least one super admin must have an SSO connection before disabling password login.",
        "zh": "关闭密码登录前，至少需要一个超级管理员已绑定 SSO。",
    },
    "reset_password_email_sent": {
        "en": "If the email exists, a password reset link has been sent",
        "zh": "如果邮箱存在，密码重置链接已发送",
    },
    "retry_failed_chunk_started": {
        "en": "Retry failed chunk started",
        "zh": "重试失败分块已开始",
    },
    "retry_failed_chunks_started": {
        "en": "Retry failed chunks started",
        "zh": "重试失败分块已开始",
    },
    "role_created": {"en": "Role created successfully", "zh": "角色创建成功"},
    "role_deleted": {"en": "Role deleted successfully", "zh": "角色删除成功"},
    "role_in_use": {
        "en": "Cannot delete role: {count} user(s) are assigned to this role",
        "zh": "无法删除角色：有 {count} 个用户分配了此角色",
    },
    "role_name_exists": {"en": "Role name already exists", "zh": "角色名已存在"},
    "role_not_found": {"en": "Role not found", "zh": "角色未找到"},
    "role_permissions_updated": {
        "en": "Role permissions updated successfully",
        "zh": "角色权限更新成功",
    },
    "role_updated": {"en": "Role updated successfully", "zh": "角色更新成功"},
    "role_with_name_exists": {
        "en": "Role with this name already exists",
        "zh": "该角色名已存在",
    },
    "rss_feed_parse_error": {
        "en": "Failed to parse the specified RSS or Atom feed",
        "zh": "无法解析指定的 RSS 或 Atom 订阅源",
    },
    "run_interaction_access_denied": {
        "en": "You cannot respond to this interaction request",
        "zh": "你无权响应该交互请求",
    },
    "run_interaction_connection_lost": {
        "en": "The MCP connection was lost; the request cannot be resumed",
        "zh": "MCP 连接已断开，该请求无法恢复",
    },
    "run_interaction_content_too_large": {
        "en": "The interaction response is too large",
        "zh": "交互响应内容过大",
    },
    "run_interaction_expired": {
        "en": "This interaction request has expired",
        "zh": "该交互请求已过期",
    },
    "run_interaction_idempotency_conflict": {
        "en": "This interaction response conflicts with a previous submission",
        "zh": "该交互响应与之前的提交冲突",
    },
    "run_interaction_invalid_response": {
        "en": "The interaction response is invalid",
        "zh": "交互响应无效",
    },
    "run_interaction_model_quota_exceeded": {
        "en": "The model quota for this sampling request is exhausted",
        "zh": "该采样请求的模型额度已用尽",
    },
    "run_interaction_not_found": {
        "en": "Interaction request not found",
        "zh": "交互请求不存在",
    },
    "run_interaction_not_pending": {
        "en": "This interaction request is no longer pending",
        "zh": "该交互请求已不处于待处理状态",
    },
    "run_interaction_sampling_failed": {
        "en": "The model could not complete the sampling request",
        "zh": "模型无法完成采样请求",
    },
    "run_interaction_schema_invalid": {
        "en": "The interaction response does not match the requested schema",
        "zh": "交互响应与请求的 schema 不匹配",
    },
    "run_interaction_secret_field_rejected": {
        "en": "Sensitive fields cannot be collected through an interaction form",
        "zh": "不能通过交互表单收集敏感字段",
    },
    "run_interaction_url_not_allowed": {
        "en": "The interaction URL is not allowed",
        "zh": "该交互 URL 不被允许",
    },
    "run_not_found": {"en": "Run not found", "zh": "运行记录未找到"},
    "run_not_waiting_for_answers": {
        "en": "Run is not waiting for user answers",
        "zh": "运行未处于等待用户输入状态",
    },
    "run_status_completed": {"en": "Completed", "zh": "已完成"},
    "run_status_completing": {"en": "Completing", "zh": "完成中"},
    "run_status_failed": {"en": "Failed", "zh": "失败"},
    "run_status_idle": {"en": "Idle", "zh": "空闲"},
    "run_status_interrupted": {"en": "Interrupted", "zh": "已中断"},
    "run_status_queued": {"en": "Queued", "zh": "排队中"},
    "run_status_running": {"en": "Running", "zh": "运行中"},
    "run_status_stopped": {"en": "Stopped", "zh": "已停止"},
    "run_status_stopping": {"en": "Stopping", "zh": "停止中"},
    "run_status_waiting": {"en": "Waiting for your answer", "zh": "等待你的回答"},
    "runway_api_error": {"en": "Runway API error", "zh": "Runway API 错误"},
    "runway_endpoint_not_found": {
        "en": "Runway endpoint not found",
        "zh": "未找到 Runway 接口端点",
    },
    "runway_image_task_missing_id": {
        "en": "Runway image task did not return an id",
        "zh": "Runway 图像任务未返回 id",
    },
    "runway_image_task_missing_output": {
        "en": "Runway image task completed without image output",
        "zh": "Runway 图像任务完成后未返回图像输出",
    },
    "runway_rate_limit_exceeded": {
        "en": "Runway rate limit exceeded",
        "zh": "Runway 触发速率限制",
    },
    "runway_request_timeout": {"en": "Runway request timeout", "zh": "Runway 请求超时"},
    "runway_task_not_found": {
        "en": "Runway task not found",
        "zh": "未找到 Runway 任务",
    },
    "runway_task_polling_timed_out": {
        "en": "Runway task polling timed out",
        "zh": "Runway 任务轮询超时",
    },
    "runway_video_task_missing_id": {
        "en": "Runway video task did not return an id",
        "zh": "Runway 视频任务未返回 id",
    },
    "sandbox_disk_limit_exceeded": {
        "en": "Sandbox disk limit exceeded during {stage}: {usage_bytes} > {limit_bytes}",
        "zh": "沙箱在 {stage} 阶段超出磁盘限制：{usage_bytes} > {limit_bytes}",
    },
    "sandbox_input_checksum_mismatch": {
        "en": "Sandbox input checksum does not match Asset metadata",
        "zh": "沙箱输入文件校验和与资源元数据不匹配",
    },
    "sandbox_input_size_mismatch": {
        "en": "Sandbox input size does not match Asset metadata",
        "zh": "沙箱输入文件大小与资源元数据不匹配",
    },
    "sandbox_missing_executable_payload": {
        "en": "Sandbox job has no executable payload",
        "zh": "沙箱任务缺少可执行内容",
    },
    "sandbox_network_allowlist_description": {
        "en": "Exact DNS hostnames permitted for sandbox HTTPS egress",
        "zh": "沙盒 HTTPS 出网允许访问的精确 DNS 主机名",
    },
    "sandbox_network_allowlist_invalid": {
        "en": "Use up to 200 exact DNS hostnames; IP addresses, wildcards, and invalid hostnames are not allowed",
        "zh": "最多填写 200 个精确 DNS 主机名；不支持 IP 地址、通配符或无效主机名",
    },
    "sandbox_process_exit_code": {
        "en": "Process exited with code {exit_code}",
        "zh": "进程退出码：{exit_code}",
    },
    "sandbox_session_required": {
        "en": "Sandbox session is required",
        "zh": "需要沙箱会话",
    },
    "sandbox_userns_unavailable": {
        "en": "Sandbox isolation unavailable: the host kernel does not permit unprivileged user namespaces. Enable them on the host kernel (see the code sandbox deployment docs for the required sysctl settings).",
        "zh": "沙箱隔离不可用：宿主内核不允许非特权用户命名空间。请在宿主内核启用（所需 sysctl 配置详见代码沙箱部署文档）。",
    },
    "search_completed": {"en": "Search completed", "zh": "搜索完成"},
    "service_unavailable": {
        "en": "Service temporarily unavailable",
        "zh": "服务暂时不可用",
    },
    "session_expired_new_login": {
        "en": "Your session has expired due to a new login from another device",
        "zh": "由于在其他设备登录，您的会话已过期",
    },
    "setting_not_found": {
        "en": "Setting '{key}' not found",
        "zh": "设置 '{key}' 未找到",
    },
    "siliconflow_api_error": {
        "en": "SiliconFlow API error",
        "zh": "SiliconFlow API 错误",
    },
    "siliconflow_endpoint_not_found": {
        "en": "SiliconFlow endpoint not found",
        "zh": "未找到 SiliconFlow 接口端点",
    },
    "siliconflow_rate_limit_exceeded": {
        "en": "SiliconFlow rate limit exceeded",
        "zh": "SiliconFlow 触发速率限制",
    },
    "siliconflow_request_timeout": {
        "en": "SiliconFlow request timeout",
        "zh": "SiliconFlow 请求超时",
    },
    "siliconflow_task_missing_request_id": {
        "en": "SiliconFlow task did not return a requestId",
        "zh": "SiliconFlow 任务未返回 requestId",
    },
    "siliconflow_task_polling_timed_out": {
        "en": "SiliconFlow task polling timed out",
        "zh": "SiliconFlow 任务轮询超时",
    },
    "skill_access_denied": {
        "en": "You don't have access to this skill",
        "zh": "您无权访问此技能",
    },
    "skill_argument_validation_failed": {
        "en": "Skill arguments failed validation",
        "zh": "技能参数校验失败",
    },
    "skill_clouisle_extension_invalid": {
        "en": "Skill Clouisle extension is invalid",
        "zh": "Skill 的 Clouisle 扩展无效",
    },
    "skill_command_template_invalid": {
        "en": "Skill command template is invalid",
        "zh": "技能命令模板无效",
    },
    "skill_command_template_required": {
        "en": "Skill command template is required",
        "zh": "技能命令模板不能为空",
    },
    "skill_command_template_variable_missing": {
        "en": "Skill command template variable is missing: {variable}",
        "zh": "技能命令模板变量缺失：{variable}",
    },
    "skill_command_too_long": {"en": "Skill command is too long", "zh": "技能命令过长"},
    "skill_created": {"en": "Skill created successfully", "zh": "技能创建成功"},
    "skill_deleted": {"en": "Skill deleted successfully", "zh": "技能删除成功"},
    "skill_description_required": {
        "en": "Skill description is required",
        "zh": "Skill 描述不能为空",
    },
    "skill_description_too_long": {
        "en": "Skill description must be at most 1024 characters",
        "zh": "Skill 描述不能超过 1024 个字符",
    },
    "skill_disabled": {"en": "Skill is disabled", "zh": "技能已禁用"},
    "skill_duplicate_name_in_source": {
        "en": "Duplicate Skill name found in the same source",
        "zh": "同一来源中存在重复的 Skill 名称",
    },
    "skill_execution_artifact_path_invalid": {
        "en": "Skill execution artifact path is invalid",
        "zh": "Skill 执行产物路径无效",
    },
    "skill_execution_artifacts_invalid": {
        "en": "Skill execution artifacts are invalid",
        "zh": "Skill 执行产物配置无效",
    },
    "skill_execution_config_invalid": {
        "en": "Skill execution config is invalid",
        "zh": "Skill 执行配置无效",
    },
    "skill_execution_extension_deprecated": {
        "en": "x-clouisle.execution is ignored: bundled scripts run through the sandbox tools",
        "zh": "已忽略 x-clouisle.execution：捆绑脚本由沙箱工具执行",
    },
    "skill_execution_failed": {"en": "Skill execution failed", "zh": "技能执行失败"},
    "skill_execution_invalid": {
        "en": "Skill execution config is invalid",
        "zh": "Skill 执行配置无效",
    },
    "skill_execution_limits_invalid": {
        "en": "Skill execution limits are invalid",
        "zh": "Skill 执行限制无效",
    },
    "skill_execution_mode_invalid": {
        "en": "Skill execution mode is invalid",
        "zh": "Skill 执行模式无效",
    },
    "skill_frontmatter_invalid": {
        "en": "Skill frontmatter is invalid",
        "zh": "Skill frontmatter 无效",
    },
    "skill_frontmatter_required": {
        "en": "SKILL.md frontmatter is required",
        "zh": "SKILL.md 必须包含 frontmatter",
    },
    "skill_frontmatter_unclosed": {
        "en": "SKILL.md frontmatter is not closed",
        "zh": "SKILL.md frontmatter 未闭合",
    },
    "skill_git_clone_failed": {
        "en": "Failed to clone Git repository",
        "zh": "克隆 Git 仓库失败",
    },
    "skill_git_clone_timeout": {
        "en": "Git repository clone timed out",
        "zh": "克隆 Git 仓库超时",
    },
    "skill_git_credentials_not_allowed": {
        "en": "Git repository URL must not include credentials",
        "zh": "Git 仓库地址不能包含凭据",
    },
    "skill_git_url_invalid": {
        "en": "Git repository URL is invalid",
        "zh": "Git 仓库地址无效",
    },
    "skill_id_required": {"en": "Skill ID is required", "zh": "技能 ID 不能为空"},
    "skill_import_installed": {
        "en": "Skills imported successfully",
        "zh": "Skills 导入成功",
    },
    "skill_import_session_expired": {
        "en": "Skill import session has expired",
        "zh": "Skill 导入会话已过期",
    },
    "skill_import_session_missing_source": {
        "en": "Skill import session source is missing",
        "zh": "Skill 导入会话缺少来源文件",
    },
    "skill_import_session_not_found": {
        "en": "Skill import session not found",
        "zh": "Skill 导入会话不存在",
    },
    "skill_invalid_input_schema": {
        "en": "Skill input schema is invalid",
        "zh": "技能输入 Schema 无效",
    },
    "skill_invalid_name": {"en": "Skill name is invalid", "zh": "技能名称无效"},
    "skill_invalid_spec": {
        "en": "Skill runtime spec is invalid",
        "zh": "技能运行规格无效",
    },
    "skill_md_must_be_utf8": {
        "en": "SKILL.md must be UTF-8 encoded",
        "zh": "SKILL.md 必须使用 UTF-8 编码",
    },
    "skill_md_not_found": {"en": "SKILL.md not found", "zh": "未找到 SKILL.md"},
    "skill_name_conflict": {
        "en": "A Skill with this name already exists",
        "zh": "已存在同名 Skill",
    },
    "skill_name_directory_mismatch": {
        "en": "Skill name does not match its directory name",
        "zh": "Skill 名称与所在目录名不一致",
    },
    "skill_name_exists": {
        "en": "Skill with this name already exists",
        "zh": "该技能名称已存在",
    },
    "skill_name_invalid": {
        "en": "Skill name must use lowercase letters, digits, and single hyphens",
        "zh": "Skill 名称只能使用小写字母、数字和单个连字符",
    },
    "skill_name_required": {"en": "Skill name is required", "zh": "Skill 名称不能为空"},
    "skill_name_too_long": {
        "en": "Skill name must be at most 64 characters",
        "zh": "Skill 名称不能超过 64 个字符",
    },
    "skill_not_configured_for_agent": {
        "en": "Skill is not configured for this agent",
        "zh": "该技能未配置到此智能体",
    },
    "skill_not_found": {"en": "Skill not found", "zh": "技能未找到"},
    "skill_package_invalid": {"en": "Skill package is invalid", "zh": "Skill 包无效"},
    "skill_package_nested_archive_not_allowed": {
        "en": "Nested archives are not allowed in Skill packages",
        "zh": "Skill 包内不允许嵌套压缩包",
    },
    "skill_package_not_in_session": {
        "en": "Skill package is not part of this import session",
        "zh": "Skill 包不属于当前导入会话",
    },
    "skill_package_path_invalid": {
        "en": "Skill package path is invalid",
        "zh": "Skill 包路径无效",
    },
    "skill_package_payload_invalid": {
        "en": "Skill package payload is invalid",
        "zh": "Skill 包载荷无效",
    },
    "skill_package_payload_missing": {
        "en": "Skill package payload is missing",
        "zh": "缺少 Skill 包载荷",
    },
    "skill_package_symlink_not_allowed": {
        "en": "Symlinks are not allowed in Skill packages",
        "zh": "Skill 包内不允许符号链接",
    },
    "skill_package_sync_failed": {
        "en": "The Skill package could not be delivered to the sandbox workspace",
        "zh": "Skill 包未能同步到沙箱工作区",
    },
    "skill_package_sync_too_large": {
        "en": "The Skill package is too large to deliver to the sandbox workspace",
        "zh": "Skill 包体积过大，无法同步到沙箱工作区",
    },
    "skill_referenced_by_agent": {
        "en": "This skill is still used by an agent",
        "zh": "该技能仍被智能体使用",
    },
    "skill_script_execution_not_ready": {
        "en": "Script Skill execution is not available yet",
        "zh": "脚本模式 Skill 执行尚不可用",
    },
    "skill_script_not_found": {
        "en": "Declared Skill script was not found",
        "zh": "未找到声明的 Skill 脚本",
    },
    "skill_script_path_invalid": {
        "en": "Skill script path is invalid",
        "zh": "Skill 脚本路径无效",
    },
    "skill_script_required": {
        "en": "Script mode requires a script path",
        "zh": "脚本模式必须声明脚本路径",
    },
    "skill_script_runtime_invalid": {
        "en": "Skill script runtime is invalid",
        "zh": "Skill 脚本运行时无效",
    },
    "skill_script_runtime_required": {
        "en": "Script mode requires a runtime",
        "zh": "脚本模式必须声明运行时",
    },
    "skill_shell_not_allowed": {
        "en": "Shell execution is not allowed for skills",
        "zh": "技能不允许使用 Shell 执行",
    },
    "skill_spec_name_mismatch": {
        "en": "Skill runtime spec name must match the skill name",
        "zh": "技能运行规格名称必须与技能名称一致",
    },
    "skill_subdir_invalid": {
        "en": "Skill source subdirectory is invalid",
        "zh": "Skill 来源子目录无效",
    },
    "skill_system_admin_required": {
        "en": "Only system administrators can manage system skills",
        "zh": "只有系统管理员可以管理系统技能",
    },
    "skill_updated": {"en": "Skill updated successfully", "zh": "技能更新成功"},
    "skill_zip_file_too_large": {
        "en": "A file in the zip package is too large",
        "zh": "Zip 包内存在过大的文件",
    },
    "skill_zip_invalid": {"en": "Zip package is invalid", "zh": "Zip 包无效"},
    "skill_zip_nested_archive_not_allowed": {
        "en": "Nested archives are not allowed in Skill zip packages",
        "zh": "Skill Zip 包内不允许嵌套压缩包",
    },
    "skill_zip_path_invalid": {
        "en": "Zip package contains an unsafe path",
        "zh": "Zip 包包含不安全路径",
    },
    "skill_zip_required": {"en": "A .zip file is required", "zh": "必须提供 .zip 文件"},
    "skill_zip_symlink_not_allowed": {
        "en": "Symlinks are not allowed in Skill zip packages",
        "zh": "Skill Zip 包内不允许符号链接",
    },
    "skill_zip_too_large": {"en": "Zip package is too large", "zh": "Zip 包过大"},
    "skill_zip_too_many_files": {
        "en": "Zip package contains too many files",
        "zh": "Zip 包文件数量过多",
    },
    "skipped_answers_must_be_empty": {
        "en": "Skipped answers must be empty",
        "zh": "跳过时回答内容必须为空",
    },
    "skipped_must_be_boolean": {
        "en": "Skipped must be a boolean",
        "zh": "跳过标识必须是布尔值",
    },
    "smtp_not_configured": {
        "en": "Email service is not configured",
        "zh": "邮件服务未配置",
    },
    "smtp_not_enabled": {"en": "Email service is not enabled", "zh": "邮件服务未启用"},
    "some_users_not_found": {"en": "Some users not found", "zh": "部分用户不存在"},
    "source_url_required": {"en": "Source URL is required", "zh": "源URL不能为空"},
    "sso_authentication_failed": {
        "en": "SSO authentication failed",
        "zh": "SSO 认证失败",
    },
    "sso_cas_response_parse_failed": {
        "en": "Failed to parse CAS response",
        "zh": "CAS 响应解析失败",
    },
    "sso_cas_validation_failed": {"en": "CAS validation failed", "zh": "CAS 校验失败"},
    "sso_connection_exists": {
        "en": "This account or Feishu identity is already linked. Unlink it first or contact an administrator.",
        "zh": "当前账号或飞书身份已有关联，请先解除关联或联系管理员。",
    },
    "sso_connection_not_found": {
        "en": "SSO connection not found",
        "zh": "SSO 连接未找到",
    },
    "sso_invalid_configuration": {
        "en": "Invalid SSO configuration",
        "zh": "SSO 配置无效",
    },
    "sso_invalid_icon_url": {
        "en": "Icon URL must start with http:// or https://",
        "zh": "图标 URL 必须以 http:// 或 https:// 开头",
    },
    "sso_invalid_provider_name": {
        "en": "Provider name must start with a lowercase letter and contain only lowercase letters, numbers, hyphens, and underscores",
        "zh": "提供商名称必须以小写字母开头，且只能包含小写字母、数字、连字符和下划线",
    },
    "sso_login_failed": {"en": "SSO login failed", "zh": "SSO 登录失败"},
    "sso_missing_authorization_code": {
        "en": "Missing authorization code",
        "zh": "缺少 authorization code",
    },
    "sso_missing_cas_ticket": {"en": "Missing CAS ticket", "zh": "缺少 CAS ticket"},
    "sso_missing_saml_response": {
        "en": "Missing SAML response",
        "zh": "缺少 SAMLResponse",
    },
    "sso_provider_config_error": {
        "en": "Provider configuration error: {error}",
        "zh": "SSO 提供商配置错误：{error}",
    },
    "sso_provider_config_error_generic": {
        "en": "Provider configuration is invalid",
        "zh": "SSO 提供商配置无效",
    },
    "sso_provider_config_valid": {
        "en": "Provider configuration is valid",
        "zh": "SSO 提供商配置有效",
    },
    "sso_provider_name_exists": {
        "en": "SSO provider name already exists",
        "zh": "SSO 提供商名称已存在",
    },
    "sso_provider_not_found": {
        "en": "SSO provider not found",
        "zh": "SSO 提供商不存在",
    },
    "sso_registration_disabled": {
        "en": "SSO registration is disabled",
        "zh": "SSO 注册已禁用",
    },
    "sso_saml_authentication_failed": {
        "en": "SAML authentication failed",
        "zh": "SAML 认证失败",
    },
    "sso_session_expired": {"en": "SSO session expired", "zh": "SSO 会话已过期"},
    "ssrf_allowed_targets_description": {
        "en": "Outbound network allowlist (SSRF exemption targets)",
        "zh": "出站网络访问白名单（SSRF 豁免目标）",
    },
    "ssrf_allowlist_entry_forbidden": {
        "en": "Cloud metadata services, multicast/unspecified addresses, and universal wildcards cannot be allowlisted",
        "zh": "禁止将云元数据服务、多播/未指定地址或全量通配符加入白名单",
    },
    "ssrf_allowlist_entry_invalid": {
        "en": "Invalid allowlist entry, must be a valid IP, CIDR network, or domain (prefix *.domain supported)",
        "zh": "白名单条目格式无效，必须为有效 IP、CIDR 网段或合法域名（支持 *.domain 前缀通配）",
    },
    "ssrf_allowlist_invalid": {
        "en": "Enter a valid list of outbound network allowlist targets (IP, CIDR, or domain)",
        "zh": "请输入有效的出站网络白名单列表（支持 IP、CIDR 网段或域名）",
    },
    "stability_content_blocked_by_moderation": {
        "en": "Content blocked by Stability moderation",
        "zh": "内容被 Stability 审核拦截",
    },
    "stability_image_generation_failed": {
        "en": "Stability image generation failed",
        "zh": "Stability 图像生成失败",
    },
    "stability_response_missing_image_bytes": {
        "en": "Stability response did not include image bytes",
        "zh": "Stability 响应未包含图像字节数据",
    },
    "stability_response_missing_image_data": {
        "en": "Stability response did not include image data",
        "zh": "Stability 响应未包含图像数据",
    },
    "stream_timeout_exceeded": {"en": "Stream timeout exceeded", "zh": "流式响应超时"},
    "success": {"en": "Success", "zh": "成功"},
    "task_dispatch_failed": {
        "en": "Failed to dispatch processing task. Please check if Redis is running.",
        "zh": "任务调度失败。请检查 Redis 是否正常运行。",
    },
    "tavily_api_key_not_configured": {
        "en": "Tavily API key not configured. Please configure it in tool settings.",
        "zh": "未配置 Tavily API Key，请在工具设置中完成配置。",
    },
    "team_access_denied": {
        "en": "Both users must be members of the team to start a chat.",
        "zh": "聊天双方都必须是该团队的成员。",
    },
    "team_admin_required": {
        "en": "Team owner or admin permission required",
        "zh": "需要团队所有者或管理员权限",
    },
    "team_created": {"en": "Team created successfully", "zh": "团队创建成功"},
    "team_deleted": {"en": "Team deleted successfully", "zh": "团队删除成功"},
    "team_id_required": {
        "en": "Select a team before running this operation",
        "zh": "请先选择团队后再执行该操作",
    },
    "team_left": {"en": "You have left the team", "zh": "您已离开团队"},
    "team_member_added": {
        "en": "Team member added successfully",
        "zh": "团队成员添加成功",
    },
    "team_member_not_found": {"en": "Team member not found", "zh": "团队成员未找到"},
    "team_member_removed": {
        "en": "Team member removed successfully",
        "zh": "团队成员移除成功",
    },
    "team_member_updated": {
        "en": "Team member updated successfully",
        "zh": "团队成员更新成功",
    },
    "team_model_already_authorized": {
        "en": "Model is already authorized to this team",
        "zh": "该模型已被授权给此团队",
    },
    "team_model_authorized": {
        "en": "Model authorized to team successfully",
        "zh": "模型授权成功",
    },
    "team_model_exists": {"en": "Team model already exists", "zh": "团队模型已存在"},
    "team_model_not_found": {
        "en": "Team model authorization not found",
        "zh": "未找到团队模型授权",
    },
    "team_model_revoked": {
        "en": "Model authorization revoked successfully",
        "zh": "模型授权已撤销",
    },
    "team_model_updated": {
        "en": "Team model authorization updated successfully",
        "zh": "团队模型授权更新成功",
    },
    "team_models_authorized": {
        "en": "Models authorized to team successfully",
        "zh": "批量授权成功",
    },
    "team_models_revoked": {
        "en": "Model authorizations revoked successfully",
        "zh": "批量撤销授权成功",
    },
    "team_name_exists": {
        "en": "Team with this name already exists",
        "zh": "该团队名称已存在",
    },
    "team_not_found": {"en": "Team not found", "zh": "团队未找到"},
    "team_owner_required": {
        "en": "Team owner permission required",
        "zh": "需要团队所有者权限",
    },
    "team_updated": {"en": "Team updated successfully", "zh": "团队更新成功"},
    "terms_acceptance_required": {
        "en": "Please agree to the terms and privacy policy before registering",
        "zh": "请先同意用户协议和隐私政策再注册",
    },
    "test_email_body_html": {
        "en": '\n<!DOCTYPE html>\n<html>\n<head>\n    <meta charset="utf-8">\n</head>\n<body style="font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">\n    <h2 style="color: #333;">✅ SMTP Configuration Test Successful</h2>\n    <p>This is a test email from <strong>{site_name}</strong>.</p>\n    <p style="color: #666;">If you received this email, your SMTP configuration is working correctly.</p>\n</body>\n</html>\n',
        "zh": '\n<!DOCTYPE html>\n<html>\n<head>\n    <meta charset="utf-8">\n</head>\n<body style="font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">\n    <h2 style="color: #333;">✅ SMTP 配置测试成功</h2>\n    <p>这是一封来自 <strong>{site_name}</strong> 的测试邮件。</p>\n    <p style="color: #666;">如果您收到了这封邮件，说明 SMTP 配置正确。</p>\n</body>\n</html>\n',
    },
    "test_email_body_text": {
        "en": "This is a test email from {site_name}.\n\nIf you received this email, your SMTP configuration is working correctly.",
        "zh": "这是一封来自 {site_name} 的测试邮件。\n\n如果您收到了这封邮件，说明 SMTP 配置正确。",
    },
    "test_email_sent": {"en": "Test email sent successfully", "zh": "测试邮件发送成功"},
    "test_email_subject": {
        "en": "【{site_name}】Test Email",
        "zh": "【{site_name}】测试邮件",
    },
    "test_notification_title": {
        "en": "【{site_name}】Test Message",
        "zh": "【{site_name}】测试消息",
    },
    "test_webhook_content": {
        "en": "This is a test message. If you received this, your Webhook configuration is working correctly.",
        "zh": "这是一条测试消息，如果您收到此消息，说明 Webhook 通知配置正确。",
    },
    "test_webhook_sent": {
        "en": "Test Webhook notification sent successfully",
        "zh": "测试 Webhook 通知发送成功",
    },
    "todo_access_denied": {
        "en": "You don't have access to this todo",
        "zh": "您无权访问此待办",
    },
    "todo_created": {"en": "Todo created successfully", "zh": "待办创建成功"},
    "todo_deleted": {"en": "Todo deleted successfully", "zh": "待办删除成功"},
    "todo_not_found": {"en": "Todo not found", "zh": "待办未找到"},
    "todo_updated": {"en": "Todo updated successfully", "zh": "待办更新成功"},
    "token_expired": {"en": "Token expired", "zh": "令牌已过期"},
    "token_revoked": {"en": "Token has been revoked", "zh": "令牌已被撤销"},
    "too_many_files": {"en": "Too many files uploaded", "zh": "上传文件数量过多"},
    "tool_access_denied": {
        "en": "You do not have access to this tool. Ask its owner or team administrator for access.",
        "zh": "你无权使用此工具。请联系工具所有者或团队管理员开通权限。",
    },
    "tool_admin_acknowledge_alert": {"en": "Acknowledge Alert", "zh": "确认系统告警"},
    "tool_admin_add_team_model": {"en": "Authorize Team Model", "zh": "授权团队模型"},
    "tool_admin_create_model": {"en": "Create Global Model", "zh": "添加全局模型"},
    "tool_admin_create_role": {"en": "Create Role", "zh": "新建角色"},
    "tool_admin_create_team": {"en": "Admin Create Team", "zh": "管理员创建团队"},
    "tool_admin_create_user": {"en": "Create User", "zh": "新建用户"},
    "tool_admin_delete_model": {"en": "Delete Global Model", "zh": "删除全局模型"},
    "tool_admin_delete_role": {"en": "Delete Role", "zh": "删除角色"},
    "tool_admin_delete_team": {"en": "Admin Delete Team", "zh": "管理员删除团队"},
    "tool_admin_delete_user": {"en": "Delete User", "zh": "删除用户"},
    "tool_admin_get_dashboard_summary": {
        "en": "Admin Dashboard Summary",
        "zh": "平台总览统计",
    },
    "tool_admin_get_observability_summary": {
        "en": "Observability Summary",
        "zh": "查看可观测性摘要",
    },
    "tool_admin_get_site_settings": {"en": "Get Site Settings", "zh": "查看站点配置"},
    "tool_admin_list_alerts": {"en": "List Alerts", "zh": "列出系统告警"},
    "tool_admin_list_models": {"en": "List Global Models", "zh": "查看全局模型"},
    "tool_admin_list_observability_runs": {
        "en": "List Observability Runs",
        "zh": "列出可观测运行记录",
    },
    "tool_admin_list_permissions": {"en": "List Permissions", "zh": "列出系统权限码"},
    "tool_admin_list_roles": {"en": "List Roles", "zh": "查看角色权限"},
    "tool_admin_list_users": {"en": "List Users", "zh": "查询用户列表"},
    "tool_admin_query_audit_logs": {"en": "Query Audit Logs", "zh": "查询审计日志"},
    "tool_admin_remove_team_model": {
        "en": "Revoke Team Model",
        "zh": "取消团队模型授权",
    },
    "tool_admin_set_default_model": {"en": "Set Default Model", "zh": "设为默认模型"},
    "tool_admin_test_model": {"en": "Test Model Connection", "zh": "测试模型连通性"},
    "tool_admin_toggle_model": {"en": "Toggle Global Model", "zh": "启停全局模型"},
    "tool_admin_update_model": {"en": "Update Global Model", "zh": "编辑全局模型"},
    "tool_admin_update_role": {"en": "Update Role", "zh": "编辑角色"},
    "tool_admin_update_site_settings": {
        "en": "Update Site Settings",
        "zh": "修改站点配置",
    },
    "tool_admin_update_team_model": {
        "en": "Update Team Model Quota",
        "zh": "更新团队模型配额",
    },
    "tool_admin_update_user": {"en": "Update User", "zh": "编辑用户"},
    "tool_admin_update_user_status": {"en": "Update User Status", "zh": "变更用户状态"},
    "tool_already_shared": {
        "en": "Tool is already shared with this team",
        "zh": "工具已经共享给该团队",
    },
    "tool_approval_already_decided": {
        "en": "This approval request has already been decided",
        "zh": "此审批请求已处理",
    },
    "tool_approval_binding_changed": {
        "en": "This approval is no longer valid because the tool, parameters or connection changed",
        "zh": "工具、参数或连接已变更，此审批不再有效",
    },
    "tool_approval_cancelled": {
        "en": "The tool approval was cancelled or is no longer valid",
        "zh": "工具执行审批已取消或已失效",
    },
    "tool_approval_conflict": {
        "en": "The approval changed while it was being decided; refresh and try again",
        "zh": "提交审批时状态已发生变化，请刷新后重试",
    },
    "tool_approval_expired": {
        "en": "The approval request has expired",
        "zh": "审批请求已过期",
    },
    "tool_approval_idempotency_conflict": {
        "en": "This request ID was already used for a different decision",
        "zh": "该请求 ID 已用于其他审批决定",
    },
    "tool_approval_input_invalid": {
        "en": "Invalid approval input",
        "zh": "审批输入无效",
    },
    "tool_approval_inside_container": {
        "en": "Tool approval is not supported inside an iteration or loop; the call was not executed",
        "zh": "迭代或循环内部不支持工具审批，未执行该调用",
    },
    "tool_approval_not_authorized": {
        "en": "You are not an approver for this request",
        "zh": "您不是此请求的审批人",
    },
    "tool_approval_policy_configuration_required": {
        "en": "This tool needs an approval policy with a valid approver before it can run",
        "zh": "该工具需要配置有效的审批人才能执行",
    },
    "tool_approval_policy_denied": {
        "en": "Tool execution was denied by policy.",
        "zh": "工具执行被安全策略拒绝。",
    },
    "tool_approval_policy_external_audience_unsupported": {
        "en": "This approval policy still names specific users or team roles, which are no longer supported. Edit it to use caller confirmation before this tool can run.",
        "zh": "该审批策略仍指定了用户或团队角色审批人，此方式已不再支持。请改为调用者确认后再运行此工具。",
    },
    "tool_approval_rejected": {
        "en": "The tool approval was rejected, so the call was not executed",
        "zh": "工具执行审批已被拒绝，未执行该调用",
    },
    "tool_approval_request_not_found": {
        "en": "Approval request not found",
        "zh": "未找到审批请求",
    },
    "tool_approval_revoked": {
        "en": "Tool execution was revoked before it could run.",
        "zh": "工具执行在运行前已被撤销。",
    },
    "tool_approval_unavailable": {
        "en": "This tool requires approval, which is not available in this execution context, so the call was not executed",
        "zh": "该工具需要审批，但当前执行上下文不支持审批，未执行该调用",
    },
    "tool_builtin_not_creatable": {
        "en": "Builtin tools are provided by the platform and cannot be created through this endpoint",
        "zh": "内置工具由平台提供，不能通过此接口创建",
    },
    "tool_code_not_defined": {
        "en": "No code defined for this tool",
        "zh": "该工具未定义代码",
    },
    "tool_colsland_add_project_agents": {
        "en": "Add Project Agents",
        "zh": "挂载项目智能体",
    },
    "tool_colsland_add_project_asset": {
        "en": "Upload Project Asset",
        "zh": "上传项目文件",
    },
    "tool_colsland_add_project_members": {
        "en": "Add Project Members",
        "zh": "添加项目成员",
    },
    "tool_colsland_batch_update_todos": {
        "en": "Batch Update Todos",
        "zh": "批量更新协屿待办",
    },
    "tool_colsland_create_document": {
        "en": "Create Colsland Document",
        "zh": "创建协屿文档",
    },
    "tool_colsland_create_document_version": {
        "en": "Create Document Version",
        "zh": "创建文档版本",
    },
    "tool_colsland_create_folder": {
        "en": "Create Project Folder",
        "zh": "创建项目文件夹",
    },
    "tool_colsland_create_project": {"en": "Create Project", "zh": "创建项目"},
    "tool_colsland_create_todo": {"en": "Create Colsland Todo", "zh": "创建协屿待办"},
    "tool_colsland_delete_document": {
        "en": "Delete Colsland Document",
        "zh": "删除协屿文档",
    },
    "tool_colsland_delete_folder": {
        "en": "Delete Project Folder",
        "zh": "删除项目文件夹",
    },
    "tool_colsland_delete_project": {"en": "Delete Project", "zh": "删除项目"},
    "tool_colsland_delete_project_asset": {
        "en": "Delete Project Asset",
        "zh": "删除项目资产",
    },
    "tool_colsland_delete_todo": {"en": "Delete Colsland Todo", "zh": "删除协屿待办"},
    "tool_colsland_edit_document": {
        "en": "Edit Colsland Document",
        "zh": "编辑协屿文档",
    },
    "tool_colsland_get_todo": {"en": "Get Todo", "zh": "查看待办详情"},
    "tool_colsland_list_document_history": {
        "en": "View Document History",
        "zh": "查看文档历史",
    },
    "tool_colsland_list_project_tree": {
        "en": "Browse Project Files",
        "zh": "浏览项目文件",
    },
    "tool_colsland_list_projects": {
        "en": "List Colsland Projects",
        "zh": "查看协屿项目",
    },
    "tool_colsland_list_todo_assignees": {
        "en": "List Todo Assignees",
        "zh": "查询可指派成员",
    },
    "tool_colsland_list_todos": {"en": "List Colsland Todos", "zh": "查看协屿待办"},
    "tool_colsland_list_trash": {"en": "View Project Trash", "zh": "查看项目回收站"},
    "tool_colsland_move_document": {
        "en": "Move Colsland Document",
        "zh": "移动协屿文档",
    },
    "tool_colsland_move_project_asset": {
        "en": "Move Project Asset",
        "zh": "移动项目资产",
    },
    "tool_colsland_read_document": {
        "en": "Read Colsland Document",
        "zh": "阅读协屿文档",
    },
    "tool_colsland_remove_project_agent": {
        "en": "Remove Project Agent",
        "zh": "移除项目智能体",
    },
    "tool_colsland_remove_project_member": {
        "en": "Remove Project Member",
        "zh": "移出项目成员",
    },
    "tool_colsland_restore_from_trash": {
        "en": "Restore From Trash",
        "zh": "从回收站恢复",
    },
    "tool_colsland_search_documents": {
        "en": "Search Colsland Documents",
        "zh": "搜索协屿文档",
    },
    "tool_colsland_update_folder": {
        "en": "Update Project Folder",
        "zh": "更新项目文件夹",
    },
    "tool_colsland_update_project": {"en": "Update Project", "zh": "更新项目"},
    "tool_colsland_update_project_member_role": {
        "en": "Update Project Member Role",
        "zh": "修改项目成员角色",
    },
    "tool_colsland_update_todo": {"en": "Update Colsland Todo", "zh": "更新协屿待办"},
    "tool_config_already_exists": {
        "en": "Tool configuration already exists",
        "zh": "工具配置已存在",
    },
    "tool_config_created": {
        "en": "Tool configuration created successfully",
        "zh": "工具配置创建成功",
    },
    "tool_config_deleted": {
        "en": "Tool configuration deleted successfully",
        "zh": "工具配置删除成功",
    },
    "tool_config_not_found": {
        "en": "Tool configuration not found",
        "zh": "工具配置不存在",
    },
    "tool_config_updated": {
        "en": "Tool configuration updated successfully",
        "zh": "工具配置更新成功",
    },
    "tool_connection_access_denied": {
        "en": "You do not have permission to use this connection",
        "zh": "你没有使用该连接的权限",
    },
    "tool_connection_default_conflict": {
        "en": "Another default connection was selected concurrently; refresh and try again",
        "zh": "另一个默认连接被同时选中，请刷新后重试",
    },
    "tool_connection_default_required": {
        "en": "Multiple personal connections are available for this tool; set a default in Connection settings or select a connection explicitly",
        "zh": "该工具存在多个个人连接，请在连接设置中设定默认连接或显式选择连接",
    },
    "tool_connection_inactive": {
        "en": "This connection is revoked or requires re-authentication; reconnect it in Connection settings",
        "zh": "该连接已撤销或需要重新认证，请在连接设置中重新连接",
    },
    "tool_connection_invalid": {
        "en": "Invalid connection configuration",
        "zh": "连接配置无效",
    },
    "tool_connection_not_found": {"en": "Connection not found", "zh": "未找到连接"},
    "tool_connection_required": {
        "en": "A connection is required: open Connection settings to add an account or sign in, then try again",
        "zh": "需要连接：请在连接设置中添加账号或重新登录，然后重试",
    },
    "tool_connection_secret_unreadable": {
        "en": "Stored connection credentials cannot be read; re-authenticate the connection",
        "zh": "无法读取已保存的连接凭据，请重新认证该连接",
    },
    "tool_connection_version_conflict": {
        "en": "The connection changed since it was selected; refresh and try again",
        "zh": "连接在选中后已变更，请刷新后重试",
    },
    "tool_create_memory_entity": {"en": "Create Memory Entity", "zh": "创建记忆实体"},
    "tool_create_memory_relation": {
        "en": "Create Memory Relation",
        "zh": "创建记忆关系",
    },
    "tool_created": {"en": "Tool created successfully", "zh": "工具创建成功"},
    "tool_deleted": {"en": "Tool deleted successfully", "zh": "工具删除成功"},
    "tool_duplicated": {"en": "Tool duplicated successfully", "zh": "工具复制成功"},
    "tool_entrypoint_invalid": {
        "en": "The tool entry point is invalid or incomplete.",
        "zh": "工具入口无效或不完整。",
    },
    "tool_execute_error": {
        "en": "Tool execution failed: {error}",
        "zh": "工具执行失败：{error}",
    },
    "tool_execute_success": {"en": "Tool executed successfully", "zh": "工具执行成功"},
    "tool_execution_access_denied": {
        "en": "You do not have permission to access this tool execution",
        "zh": "您没有权限访问此工具执行记录",
    },
    "tool_execution_claim_conflict": {
        "en": "This tool execution is already being processed",
        "zh": "此工具执行正在被处理",
    },
    "tool_execution_failed": {"en": "Tool execution failed", "zh": "工具执行失败"},
    "tool_execution_invalid_state": {
        "en": "This tool execution is not in a valid state for that action",
        "zh": "此工具执行记录当前状态不允许该操作",
    },
    "tool_execution_not_found": {
        "en": "Tool execution not found",
        "zh": "未找到工具执行记录",
    },
    "tool_execution_not_ready": {
        "en": "This tool execution cannot run from its current state",
        "zh": "此工具执行当前状态无法运行",
    },
    "tool_execution_outcome_unknown": {
        "en": "The tool call's outcome is unknown; it was not retried automatically",
        "zh": "工具调用结果未知，未自动重试",
    },
    "tool_execution_parameters_unreadable": {
        "en": "The approved tool parameters could not be read",
        "zh": "无法读取已批准的工具参数",
    },
    "tool_execution_timeout": {
        "en": "Tool execution timed out.",
        "zh": "工具执行超时。",
    },
    "tool_get_memory_subgraph": {"en": "Get Memory Subgraph", "zh": "获取记忆关系图"},
    "tool_knowledge_search": {"en": "Knowledge Search", "zh": "知识库搜索"},
    "tool_list_knowledge_bases": {"en": "List Knowledge Bases", "zh": "查看知识库"},
    "tool_name_ambiguous": {
        "en": "Multiple tools share this name; pass team_id to disambiguate",
        "zh": "多个工具使用相同名称，请传入 team_id 以区分",
    },
    "tool_name_exists": {
        "en": "Tool with this name already exists",
        "zh": "该工具名称已存在",
    },
    "tool_name_invalid_format": {
        "en": "Tool name must start with a letter and contain only letters, numbers, and underscores",
        "zh": "工具名称必须以字母开头，且只能包含字母、数字和下划线",
    },
    "tool_name_required": {"en": "Tool name is required", "zh": "工具名称不能为空"},
    "tool_not_found": {"en": "Tool not found", "zh": "工具未找到"},
    "tool_oauth_callback_failed": {
        "en": "OAuth authorization failed",
        "zh": "OAuth 授权失败",
    },
    "tool_oauth_client_registration_failed": {
        "en": "Automatic OAuth client registration failed",
        "zh": "OAuth 客户端自动注册失败",
    },
    "tool_oauth_client_registration_required": {
        "en": "No OAuth client is registered and automatic registration is unavailable",
        "zh": "未注册 OAuth 客户端，且无法自动注册",
    },
    "tool_oauth_client_secret_required": {
        "en": "An OAuth client secret is required; ask a tool administrator to configure it",
        "zh": "需要 OAuth 客户端密钥，请联系工具管理员配置",
    },
    "tool_oauth_config_invalid": {
        "en": "The tool OAuth configuration is invalid",
        "zh": "工具 OAuth 配置无效",
    },
    "tool_oauth_discovery_failed": {
        "en": "OAuth discovery failed for this server",
        "zh": "此服务器的 OAuth 发现失败",
    },
    "tool_oauth_exchange_failed": {
        "en": "Failed to exchange the OAuth authorization code",
        "zh": "OAuth 授权码交换失败",
    },
    "tool_oauth_expired": {
        "en": "The OAuth authorization request has expired; start again",
        "zh": "OAuth 授权请求已过期，请重新发起",
    },
    "tool_oauth_not_supported": {
        "en": "This server does not support OAuth",
        "zh": "此服务器不支持 OAuth",
    },
    "tool_oauth_pkce_unsupported": {
        "en": "The OAuth provider does not support PKCE S256",
        "zh": "OAuth 提供方不支持 PKCE S256",
    },
    "tool_oauth_provider_error": {
        "en": "The OAuth provider reported an error",
        "zh": "OAuth 提供方返回错误",
    },
    "tool_oauth_reauth_required": {
        "en": "The external account must be reauthorized",
        "zh": "外部账号需要重新授权",
    },
    "tool_oauth_refresh_failed": {
        "en": "OAuth token refresh failed",
        "zh": "OAuth 令牌刷新失败",
    },
    "tool_oauth_scope_escalation": {
        "en": "The OAuth provider requested broader permissions than approved",
        "zh": "OAuth 提供方请求的权限范围超出了已批准范围",
    },
    "tool_oauth_state_invalid": {
        "en": "The OAuth authorization request is invalid or has expired",
        "zh": "OAuth 授权请求无效或已过期",
    },
    "tool_oauth_version_conflict": {
        "en": "The connection changed since authorization started; try again",
        "zh": "连接在授权开始后已变更，请重试",
    },
    "tool_payload_not_recorded": {
        "en": "Tool payload not recorded",
        "zh": "未记录工具载荷",
    },
    "tool_platform_add_kb_document": {"en": "Add KB Document", "zh": "添加知识库文档"},
    "tool_platform_add_kb_url_document": {
        "en": "Add KB URL Document",
        "zh": "添加知识库网页文档",
    },
    "tool_platform_add_team_member": {"en": "Add Team Member", "zh": "添加团队成员"},
    "tool_platform_add_workflow_node": {
        "en": "Add Workflow Node",
        "zh": "添加工作流节点",
    },
    "tool_platform_call_agent": {"en": "Call Agent", "zh": "调用智能体"},
    "tool_platform_cancel_agent_run": {
        "en": "Cancel Agent Run",
        "zh": "取消智能体运行",
    },
    "tool_platform_cancel_workflow_run": {
        "en": "Cancel Workflow Run",
        "zh": "取消工作流运行",
    },
    "tool_platform_create_agent": {"en": "Create Agent", "zh": "创建智能体"},
    "tool_platform_create_custom_tool": {
        "en": "Create Custom Tool",
        "zh": "创建自定义工具",
    },
    "tool_platform_create_kb": {"en": "Create Knowledge Base", "zh": "创建知识库"},
    "tool_platform_create_kb_chunk": {"en": "Create KB Chunk", "zh": "新增知识库分块"},
    "tool_platform_create_mcp_server": {
        "en": "Create MCP Server",
        "zh": "创建 MCP 服务",
    },
    "tool_platform_create_skill": {"en": "Create Skill", "zh": "创建技能"},
    "tool_platform_create_workflow": {"en": "Create Workflow", "zh": "创建工作流"},
    "tool_platform_delete_agent": {"en": "Delete Agent", "zh": "删除智能体"},
    "tool_platform_delete_conversation": {
        "en": "Delete Conversation",
        "zh": "删除历史对话",
    },
    "tool_platform_delete_kb": {"en": "Delete Knowledge Base", "zh": "删除知识库"},
    "tool_platform_delete_kb_chunk": {"en": "Delete KB Chunk", "zh": "删除知识库分块"},
    "tool_platform_delete_kb_document": {
        "en": "Delete KB Document",
        "zh": "删除知识库文档",
    },
    "tool_platform_delete_mcp_server": {
        "en": "Delete MCP Server",
        "zh": "删除 MCP 服务",
    },
    "tool_platform_delete_memory": {"en": "Delete Memory", "zh": "删除长期记忆"},
    "tool_platform_delete_memory_relation": {
        "en": "Delete Memory Relation",
        "zh": "删除记忆关系",
    },
    "tool_platform_delete_skill": {"en": "Delete Skill", "zh": "删除技能"},
    "tool_platform_delete_tool": {"en": "Delete Custom Tool", "zh": "删除自定义工具"},
    "tool_platform_delete_workflow": {"en": "Delete Workflow", "zh": "删除工作流"},
    "tool_platform_delete_workflow_node": {
        "en": "Delete Workflow Node",
        "zh": "删除工作流节点",
    },
    "tool_platform_duplicate_agent": {"en": "Duplicate Agent", "zh": "复制智能体"},
    "tool_platform_duplicate_tool": {"en": "Duplicate Tool", "zh": "复制工具"},
    "tool_platform_duplicate_workflow": {
        "en": "Duplicate Workflow",
        "zh": "复制工作流",
    },
    "tool_platform_get_agent": {"en": "Get Agent Details", "zh": "查看智能体详情"},
    "tool_platform_get_agent_run": {"en": "Get Agent Run", "zh": "查询智能体运行"},
    "tool_platform_get_agent_stats": {"en": "Get Agent Stats", "zh": "查看智能体统计"},
    "tool_platform_get_conversation": {"en": "Get Conversation", "zh": "查看历史对话"},
    "tool_platform_get_guide": {"en": "Get Platform Guide", "zh": "查看平台操作指南"},
    "tool_platform_get_kb": {"en": "Get Knowledge Base", "zh": "查看知识库详情"},
    "tool_platform_get_kb_document": {
        "en": "Get KB Document",
        "zh": "查看知识库文档详情",
    },
    "tool_platform_get_kb_stats": {"en": "Get KB Stats", "zh": "查看知识库统计"},
    "tool_platform_get_me": {"en": "Get My Profile", "zh": "查看个人资料"},
    "tool_platform_get_skill": {"en": "Get Skill Details", "zh": "查看技能详情"},
    "tool_platform_get_team": {"en": "Get Team", "zh": "查看团队详情"},
    "tool_platform_get_tool": {"en": "Get Tool Details", "zh": "查看工具详情"},
    "tool_platform_get_workflow": {
        "en": "Get Workflow Details",
        "zh": "查看工作流详情",
    },
    "tool_platform_get_workflow_run": {
        "en": "Get Workflow Run",
        "zh": "查询工作流运行",
    },
    "tool_platform_inspect_workflow_nodes": {
        "en": "Inspect Workflow Nodes",
        "zh": "检查工作流节点",
    },
    "tool_platform_leave_team": {"en": "Leave Team", "zh": "退出团队"},
    "tool_platform_list_agents": {"en": "List Agents", "zh": "列出智能体"},
    "tool_platform_list_api_keys": {"en": "List API Keys", "zh": "列出 API 密钥"},
    "tool_platform_list_conversations": {
        "en": "List Conversations",
        "zh": "列出历史对话",
    },
    "tool_platform_list_kb_chunks": {"en": "List KB Chunks", "zh": "列出知识库分块"},
    "tool_platform_list_kb_documents": {
        "en": "List KB Documents",
        "zh": "列出知识库文档",
    },
    "tool_platform_list_kb_shares": {
        "en": "List KB Shares",
        "zh": "查看知识库共享列表",
    },
    "tool_platform_list_memories": {"en": "List Memories", "zh": "列出长期记忆"},
    "tool_platform_list_memory_relations": {
        "en": "List Memory Relations",
        "zh": "列出记忆关系",
    },
    "tool_platform_list_pending_approvals": {
        "en": "List Pending Approvals",
        "zh": "查看待处理审批",
    },
    "tool_platform_list_team_models": {
        "en": "List Team Models",
        "zh": "列出团队可用模型",
    },
    "tool_platform_list_teams": {"en": "List Teams", "zh": "列出团队"},
    "tool_platform_list_tool_shares": {
        "en": "List Tool Shares",
        "zh": "查看工具共享列表",
    },
    "tool_platform_list_tools_and_skills": {
        "en": "List Tools & Skills",
        "zh": "列出工具与技能",
    },
    "tool_platform_list_workflows": {"en": "List Workflows", "zh": "列出工作流"},
    "tool_platform_publish_agent": {"en": "Publish Agent", "zh": "发布智能体"},
    "tool_platform_publish_workflow": {"en": "Publish Workflow", "zh": "发布工作流"},
    "tool_platform_reindex_kb_document": {
        "en": "Reindex KB Document",
        "zh": "重建文档索引",
    },
    "tool_platform_remove_team_member": {
        "en": "Remove Team Member",
        "zh": "移出团队成员",
    },
    "tool_platform_revoke_api_key": {"en": "Revoke API Key", "zh": "吊销 API 密钥"},
    "tool_platform_run_workflow": {"en": "Run Workflow", "zh": "运行工作流"},
    "tool_platform_share_kb": {"en": "Share Knowledge Base", "zh": "共享知识库"},
    "tool_platform_share_tool": {"en": "Share Tool", "zh": "共享工具"},
    "tool_platform_toggle_api_key": {"en": "Toggle API Key", "zh": "启停 API 密钥"},
    "tool_platform_toggle_skill": {"en": "Toggle Skill", "zh": "启停技能"},
    "tool_platform_toggle_tool": {"en": "Toggle Tool", "zh": "启停工具"},
    "tool_platform_transfer_team_ownership": {
        "en": "Transfer Team Ownership",
        "zh": "转让团队所有权",
    },
    "tool_platform_unpublish_agent": {"en": "Unpublish Agent", "zh": "下架智能体"},
    "tool_platform_unpublish_workflow": {
        "en": "Unpublish Workflow",
        "zh": "下架工作流",
    },
    "tool_platform_unshare_kb": {
        "en": "Unshare Knowledge Base",
        "zh": "取消知识库共享",
    },
    "tool_platform_unshare_tool": {"en": "Unshare Tool", "zh": "取消工具共享"},
    "tool_platform_update_agent": {"en": "Update Agent", "zh": "更新智能体"},
    "tool_platform_update_api_key": {"en": "Update API Key", "zh": "编辑 API 密钥"},
    "tool_platform_update_custom_tool": {
        "en": "Update Custom Tool",
        "zh": "更新自定义工具",
    },
    "tool_platform_update_kb": {"en": "Update Knowledge Base", "zh": "更新知识库"},
    "tool_platform_update_kb_chunk": {"en": "Update KB Chunk", "zh": "编辑知识库分块"},
    "tool_platform_update_kb_document": {
        "en": "Update KB Document",
        "zh": "更新知识库文档",
    },
    "tool_platform_update_mcp_server": {
        "en": "Update MCP Server",
        "zh": "更新 MCP 服务",
    },
    "tool_platform_update_me": {"en": "Update My Profile", "zh": "更新个人资料"},
    "tool_platform_update_skill": {"en": "Update Skill", "zh": "更新技能"},
    "tool_platform_update_team": {"en": "Update Team", "zh": "更新团队"},
    "tool_platform_update_team_member_role": {
        "en": "Update Team Member Role",
        "zh": "变更成员角色",
    },
    "tool_platform_update_workflow_edges": {
        "en": "Update Workflow Edges",
        "zh": "更新工作流连线",
    },
    "tool_platform_update_workflow_meta": {
        "en": "Update Workflow Meta",
        "zh": "更新工作流信息",
    },
    "tool_platform_update_workflow_node": {
        "en": "Update Workflow Node",
        "zh": "更新工作流节点",
    },
    "tool_search_memory": {"en": "Search Memory", "zh": "搜索记忆"},
    "tool_secret_inline_not_allowed": {
        "en": "Secret values are not accepted in tool definitions: {fields}. Declare a connection field and store the secret in a connection, then reference it as {{{{field}}}}.",
        "zh": "工具定义不接受明文密钥：{fields}。请声明连接字段并将密钥保存到连接中，然后以 {{{{field}}}} 占位符引用。",
    },
    "tool_share_not_found": {"en": "Tool share not found", "zh": "工具共享记录不存在"},
    "tool_shared_successfully": {
        "en": "Tool shared successfully",
        "zh": "工具共享成功",
    },
    "tool_unshared_successfully": {
        "en": "Tool sharing revoked successfully",
        "zh": "工具共享已取消",
    },
    "tool_update_memory_entity": {"en": "Update Memory Entity", "zh": "更新记忆实体"},
    "tool_updated": {"en": "Tool updated successfully", "zh": "工具更新成功"},
    "totp_already_enabled": {
        "en": "Two-factor authentication is already enabled",
        "zh": "双因素认证已经启用",
    },
    "totp_disabled": {
        "en": "Two-factor authentication disabled successfully",
        "zh": "双因素认证已禁用",
    },
    "totp_enabled": {
        "en": "Two-factor authentication enabled successfully",
        "zh": "双因素认证已启用",
    },
    "totp_invalid": {"en": "Invalid authentication code", "zh": "验证码无效"},
    "totp_not_enabled": {
        "en": "Two-factor authentication is not enabled",
        "zh": "双因素认证未启用",
    },
    "totp_rate_limited": {
        "en": "Too many failed attempts. Please try again in {seconds} seconds.",
        "zh": "尝试次数过多，请在 {seconds} 秒后重试。",
    },
    "totp_required": {
        "en": "Two-factor authentication required",
        "zh": "需要双因素认证",
    },
    "totp_setup_expired": {
        "en": "TOTP setup session expired. Please start again.",
        "zh": "TOTP 设置会话已过期，请重新开始。",
    },
    "totp_setup_required": {
        "en": "Two-factor authentication setup required by administrator",
        "zh": "管理员要求设置双因素认证",
    },
    "totp_verification_success": {
        "en": "Two-factor authentication verified successfully",
        "zh": "双因素认证验证成功",
    },
    "trajectory_entry_not_found": {
        "en": "Trajectory entry not found",
        "zh": "轨迹记录未找到",
    },
    "truncation_marker": {
        "en": "...[content truncated]...",
        "zh": "...[内容已截断]...",
    },
    "truncation_middle_marker": {
        "en": "...[middle content truncated, {count} characters]...",
        "zh": "...[中间内容已截断，共 {count} 字符]...",
    },
    "unauthorized": {"en": "Unauthorized", "zh": "未授权"},
    "unit_convert_unsupported_units": {
        "en": "Cannot convert between {from_unit} and {to_unit}",
        "zh": "无法在 {from_unit} 和 {to_unit} 之间转换",
    },
    "unknown": {"en": "Unknown", "zh": "未知"},
    "unknown_error": {"en": "Unknown error", "zh": "未知错误"},
    "unknown_error_generic": {"en": "Unknown error", "zh": "未知错误"},
    "unsupported_code_execution_language": {
        "en": "Unsupported language: {language}. Only 'javascript' and 'python' are supported.",
        "zh": "不支持的语言：{language}。仅支持 'javascript' 和 'python'。",
    },
    "unsupported_custom_tool_type": {
        "en": "Unsupported custom tool type: {tool_type}",
        "zh": "不支持的自定义工具类型：{tool_type}",
    },
    "unsupported_file_type": {"en": "Unsupported file type", "zh": "不支持的文件类型"},
    "unsupported_protocol": {
        "en": "Unsupported SSO protocol",
        "zh": "不支持的 SSO 协议",
    },
    "unsupported_tool_type": {"en": "Unsupported tool type", "zh": "不支持的工具类型"},
    "user_activated": {"en": "User activated successfully", "zh": "用户激活成功"},
    "user_already_active": {"en": "User is already active", "zh": "用户已经是激活状态"},
    "user_already_inactive": {
        "en": "User is already inactive",
        "zh": "用户已经是禁用状态",
    },
    "user_context_required": {"en": "User context is required", "zh": "需要用户上下文"},
    "user_context_required_for_memory_tools": {
        "en": "User context required for memory tools",
        "zh": "记忆工具需要用户上下文",
    },
    "user_created": {"en": "User created successfully", "zh": "用户创建成功"},
    "user_deactivated": {"en": "User deactivated successfully", "zh": "用户已禁用"},
    "user_deleted": {"en": "User deleted successfully", "zh": "用户删除成功"},
    "user_not_found": {"en": "User not found", "zh": "用户未找到"},
    "user_updated": {"en": "User updated successfully", "zh": "用户更新成功"},
    "user_with_email_exists": {
        "en": "The user with this email already exists in the system.",
        "zh": "该邮箱已存在于系统中。",
    },
    "user_with_id_not_exists": {
        "en": "The user with this id does not exist in the system",
        "zh": "该ID的用户不存在于系统中",
    },
    "user_with_username_exists": {
        "en": "The user with this username already exists in the system.",
        "zh": "该用户名已存在于系统中。",
    },
    "username_already_registered": {
        "en": "Username already registered",
        "zh": "用户名已被注册",
    },
    "username_exists": {"en": "Username already exists", "zh": "用户名已存在"},
    "validation_error": {"en": "Validation error", "zh": "验证错误"},
    "validation_error_ge": {
        "en": "Value must be greater than or equal to {limit}",
        "zh": "值必须大于或等于 {limit}",
    },
    "validation_error_gt": {
        "en": "Value must be greater than {limit}",
        "zh": "值必须大于 {limit}",
    },
    "validation_error_le": {
        "en": "Value must be less than or equal to {limit}",
        "zh": "值必须小于或等于 {limit}",
    },
    "validation_error_lt": {
        "en": "Value must be less than {limit}",
        "zh": "值必须小于 {limit}",
    },
    "vector_search_failed": {
        "en": "Knowledge retrieval failed. Please try again.",
        "zh": "知识检索失败，请稍后重试。",
    },
    "vector_update_failed": {
        "en": "Failed to update vector store",
        "zh": "向量存储更新失败",
    },
    "verification_code_invalid": {
        "en": "Invalid verification code",
        "zh": "验证码无效",
    },
    "verification_email_code_or_token_required": {
        "en": "Either email and code, or token, must be provided",
        "zh": "必须提供 email 和 code，或提供 token",
    },
    "verification_email_sent": {
        "en": "Verification email has been sent",
        "zh": "验证邮件已发送",
    },
    "verification_token_invalid": {
        "en": "Verification link is invalid or expired",
        "zh": "验证链接无效或已过期",
    },
    "version_not_found": {"en": "Message version not found", "zh": "消息版本未找到"},
    "version_not_in_group": {
        "en": "Message version does not belong to this group",
        "zh": "消息版本不属于此分组",
    },
    "video_generation_duration_exceeds_agent_limit": {
        "en": "Video duration exceeds the agent limit ({max_duration}s)",
        "zh": "视频时长超出当前智能体限制（{max_duration}s）",
    },
    "video_generation_failed": {
        "en": "Video generation failed: {error}",
        "zh": "视频生成失败：{error}",
    },
    "video_generation_failed_safe": {
        "en": "Video generation failed. Please try again.",
        "zh": "视频生成失败，请重试。",
    },
    "video_generation_not_enabled_for_agent": {
        "en": "Video generation is not enabled for this agent",
        "zh": "当前智能体未启用视频生成",
    },
    "video_generation_output_unavailable": {
        "en": "The generated video could not be added to this project.",
        "zh": "生成的视频无法添加到当前项目。",
    },
    "video_generation_pending_expired": {
        "en": "Video generation timed out before it finished.",
        "zh": "视频生成超时，未能完成。",
    },
    "video_generation_started": {
        "en": "Video generation started. Task {task_id} is {status}. Prompt: {prompt}",
        "zh": "视频生成已开始。任务 {task_id} 当前状态为 {status}。提示词：{prompt}",
    },
    "video_generation_succeeded": {
        "en": "Video generation succeeded using model {model}. Prompt: {prompt}",
        "zh": "视频生成成功。使用模型 {model}。提示词：{prompt}",
    },
    "video_reference_image_requires_remote_url": {
        "en": "Provider {provider} requires a public image URL for video start-frame references",
        "zh": "服务商 {provider} 需要公网图片 URL 才能作为视频首帧参考",
    },
    "video_reference_images_not_supported_for_model": {
        "en": "The selected video model does not support uploaded images as starting-frame references yet",
        "zh": "当前选择的视频模型暂不支持将上传图片作为首帧参考",
    },
    "volcengine_api_error": {"en": "Volcengine API error", "zh": "Volcengine API 错误"},
    "volcengine_endpoint_not_found": {
        "en": "Volcengine endpoint not found",
        "zh": "未找到 Volcengine 接口端点",
    },
    "volcengine_image_invalid_parameter": {
        "en": "Invalid Volcengine image parameter: {field}",
        "zh": "火山方舟图片参数无效：{field}",
    },
    "volcengine_image_response_missing_output": {
        "en": "Volcengine image response did not contain generated images",
        "zh": "火山方舟图片响应未包含生成结果",
    },
    "volcengine_rate_limit_exceeded": {
        "en": "Volcengine rate limit exceeded",
        "zh": "Volcengine 触发速率限制",
    },
    "volcengine_request_timeout": {
        "en": "Volcengine request timeout",
        "zh": "Volcengine 请求超时",
    },
    "volcengine_task_missing_id": {
        "en": "Volcengine task did not return an id",
        "zh": "Volcengine 任务未返回 id",
    },
    "volcengine_task_not_found": {
        "en": "Volcengine task not found",
        "zh": "未找到 Volcengine 任务",
    },
    "volcengine_task_polling_timed_out": {
        "en": "Volcengine task polling timed out",
        "zh": "Volcengine 任务轮询超时",
    },
    "volcengine_video_response_missing_output": {
        "en": "Volcengine video task completed without video output",
        "zh": "火山方舟视频任务已完成，但未返回视频结果",
    },
    "web_search_api_error": {
        "en": "Search API error: {status_code}",
        "zh": "搜索 API 错误：{status_code}",
    },
    "web_search_credentials_unreadable": {
        "en": "The saved search credential cannot be decrypted; replace it in site configuration",
        "zh": "无法解密已保存的搜索凭证，请在站点配置中替换",
    },
    "web_search_default_engine_disabled": {
        "en": "The default search provider must be enabled",
        "zh": "默认搜索服务必须处于启用状态",
    },
    "web_search_default_engine_invalid": {
        "en": "Select a valid site default search provider",
        "zh": "请选择有效的站点默认搜索服务",
    },
    "web_search_engine_disabled": {
        "en": "The site search provider {engine} is disabled",
        "zh": "站点搜索服务 {engine} 已停用",
    },
    "web_search_engine_not_configured": {
        "en": "The site search provider {engine} is missing required configuration",
        "zh": "站点搜索服务 {engine} 缺少必要配置",
    },
    "web_search_not_configured": {
        "en": "Site web search is not configured; contact the site administrator",
        "zh": "站点尚未配置网页搜索，请联系站点管理员",
    },
    "web_search_searxng_base_url_invalid": {
        "en": "Enter the SearXNG instance root URL without /search, credentials, query parameters or a fragment",
        "zh": "请填写 SearXNG 实例根地址，不包含 /search、账号密码、查询参数或片段",
    },
    "web_search_searxng_base_url_required": {
        "en": "Configure a SearXNG instance Base URL before enabling it",
        "zh": "请先配置 SearXNG 实例 Base URL，再启用服务",
    },
    "web_search_searxng_empty_results": {
        "en": "The SearXNG instance returned no usable search results",
        "zh": "SearXNG 实例未返回可用搜索结果",
    },
    "web_search_searxng_forbidden": {
        "en": "SearXNG denied access; check gateway authentication and enable JSON output in the instance",
        "zh": "SearXNG 拒绝访问，请检查网关认证并在实例中启用 JSON 输出",
    },
    "web_search_searxng_https_required": {
        "en": "SearXNG bearer authentication requires an HTTPS Base URL",
        "zh": "SearXNG 使用 Bearer 认证时，Base URL 必须为 HTTPS",
    },
    "web_search_searxng_invalid_response": {
        "en": "The SearXNG instance did not return a valid JSON search response",
        "zh": "SearXNG 实例未返回有效的 JSON 搜索响应",
    },
    "web_search_searxng_redirect": {
        "en": "The SearXNG instance returned a redirect; configure its final Base URL",
        "zh": "SearXNG 实例返回了重定向，请配置最终 Base URL",
    },
    "web_search_searxng_timeout": {
        "en": "The configured SearXNG instance timed out",
        "zh": "已配置的 SearXNG 实例请求超时",
    },
    "web_search_searxng_token_confirmation_required": {
        "en": "Changing the SearXNG instance requires replacing or clearing its saved bearer token",
        "zh": "修改 SearXNG 实例地址时，必须明确替换或清除已保存的 Bearer Token",
    },
    "web_search_site_managed": {
        "en": "Web search is managed through the dedicated site administrator configuration",
        "zh": "网页搜索由站点管理员在专用配置入口集中管理",
    },
    "web_search_unsupported_engine": {
        "en": "Unsupported search engine: {search_engine}",
        "zh": "不支持的搜索引擎：{search_engine}",
    },
    "webhook_not_configured": {
        "en": "Webhook is not configured",
        "zh": "Webhook 未配置",
    },
    "webhook_not_enabled": {"en": "Webhook is not enabled", "zh": "Webhook 未启用"},
    "webhook_send_failed": {
        "en": "Failed to send Webhook notification",
        "zh": "Webhook 通知发送失败",
    },
    "webhook_token_regenerated": {
        "en": "Webhook token regenerated successfully",
        "zh": "Webhook 令牌重新生成成功",
    },
    "webhook_trigger_disabled": {
        "en": "Webhook trigger is not enabled for this workflow",
        "zh": "此工作流未启用 Webhook 触发",
    },
    "wechat_agent_agents_footer": {
        "en": "Send /use <number> to switch. Wait for confirmation before sending your next message. Numbers may change when the list changes.",
        "zh": "发送 /使用 <编号> 切换，收到成功确认后再发送新消息。列表变化时编号可能改变。",
    },
    "wechat_agent_agents_header": {"en": "Available Agents:", "zh": "可用智能体："},
    "wechat_agent_answer_invalid_choice": {
        "en": "Please choose one of: {options}",
        "zh": "请选择其中一项：{options}",
    },
    "wechat_agent_answer_required": {
        "en": "This question still needs an answer: {question}",
        "zh": "这个问题还需要回答：{question}",
    },
    "wechat_agent_answer_skipped": {
        "en": "Questions skipped.",
        "zh": "已跳过这些问题。",
    },
    "wechat_agent_attachments_disabled": {
        "en": "This Agent does not accept file attachments.",
        "zh": "此 Agent 未开放文件附件。",
    },
    "wechat_agent_binding_disconnected": {
        "en": "The WeChat connection is no longer active.",
        "zh": "微信连接已失效。",
    },
    "wechat_agent_busy": {
        "en": "The previous message is still being processed. Please wait for it to finish.",
        "zh": "上一条消息仍在处理中，请等待完成。",
    },
    "wechat_agent_config_missing": {
        "en": "No Agent is configured for this connection.",
        "zh": "该连接尚未配置 Agent。",
    },
    "wechat_agent_context_missing": {
        "en": "WeChat reply context is unavailable. View the result in the web conversation.",
        "zh": "微信回复上下文不可用，请在网页会话中查看结果。",
    },
    "wechat_agent_conversation_missing": {
        "en": "The Agent session has no conversation yet.",
        "zh": "Agent 会话尚未建立对话。",
    },
    "wechat_agent_file_too_large": {
        "en": "The attachment exceeds the Agent size limit.",
        "zh": "附件超过 Agent 的大小限制。",
    },
    "wechat_agent_file_type_unsupported": {
        "en": "This attachment type is not allowed by the Agent.",
        "zh": "此 Agent 不允许该附件类型。",
    },
    "wechat_agent_help": {
        "en": "Commands: /agents lists available Agents; /use <number> switches the Agent when idle; /new starts a new conversation; /stop stops the task and cancels queued messages; /status shows status; /help shows help; /skip skips pending questions.",
        "zh": "命令：/智能体（/agents）查看可用智能体；/使用 <编号>（/use <number>）在空闲时切换智能体；/新对话（/new）开始新对话；/停止（/stop）停止任务并取消排队消息；/状态（/status）查看状态；/帮助（/help）查看帮助；/跳过（/skip）跳过待答问题。",
    },
    "wechat_agent_media_failed": {
        "en": "The attachment could not be downloaded from WeChat. Please send it again.",
        "zh": "未能从微信下载该附件，请重新发送。",
    },
    "wechat_agent_media_unsupported": {
        "en": "This message type is not supported by the connected Agent.",
        "zh": "该消息类型暂不支持接入此 Agent。",
    },
    "wechat_agent_new_conversation": {
        "en": "Your next message will start a new conversation.",
        "zh": "下一条消息将开始新的对话。",
    },
    "wechat_agent_no_agents": {
        "en": "No published Agents are available to you.",
        "zh": "暂无你有权使用的已发布智能体。",
    },
    "wechat_agent_no_output": {
        "en": "The Agent finished without producing a visible reply.",
        "zh": "Agent 已完成，但没有产生可见回复。",
    },
    "wechat_agent_purpose_inactive": {
        "en": "This connection is not currently using the Agent application.",
        "zh": "该连接当前未启用 Agent 应用用途。",
    },
    "wechat_agent_questions_partial": {
        "en": "Answered {done} of {total} questions. Send the remaining answer, or /skip to skip.",
        "zh": "已回答 {done}/{total} 个问题，请继续回答，或发送 /跳过（/skip）跳过。",
    },
    "wechat_agent_received": {"en": "🤔Thinking...", "zh": "🤔思考中..."},
    "wechat_agent_run_failed": {
        "en": "The Agent task did not finish. Open the conversation for details.",
        "zh": "Agent 任务未完成，请打开对话查看详情。",
    },
    "wechat_agent_status": {"en": "Status: {status}", "zh": "状态：{status}"},
    "wechat_agent_stopped": {
        "en": "Stopped. Queued messages were cancelled.",
        "zh": "已停止，排队中的消息已取消。",
    },
    "wechat_agent_too_many_files": {
        "en": "There are too many attachments in one message.",
        "zh": "单条消息的附件数量超过限制。",
    },
    "wechat_agent_unknown_command": {
        "en": "Unknown command. Send /help to see available commands.",
        "zh": "未知命令，发送 /帮助（/help）查看可用命令。",
    },
    "wechat_agent_use_current": {
        "en": "Already using {agent}. Your conversation and settings are unchanged.",
        "zh": "正在使用 {agent}，会话与配置不变。",
    },
    "wechat_agent_use_invalid": {
        "en": "That Agent is not in your available list. Send /agents to see the current list.",
        "zh": "该智能体不在你的可用列表中，请发送 /智能体 查看当前列表。",
    },
    "wechat_agent_use_missing": {
        "en": "Send /use <number>, using a number from /agents.",
        "zh": "请发送 /使用 <编号>，编号来自 /智能体 列表。",
    },
    "wechat_agent_use_selected": {
        "en": "Now using {agent}. New messages will use it. Its previous conversation is kept; input variables use defaults and speech recognition is not configured. You can adjust these in Personal settings → WeChat iLink.",
        "zh": "已切换到 {agent}，后续新消息将使用该智能体，并保留它原有的会话。输入变量使用默认值，语音识别模型未配置，可在个人设置 → 微信 iLink 中调整。",
    },
    "wechat_agent_use_variables": {
        "en": "This Agent needs input variables. Configure it in Personal settings → WeChat iLink, then save. Your current Agent is unchanged.",
        "zh": "该智能体需要配置输入变量，请到个人设置 → 微信 iLink 中填写并保存。当前智能体未改变。",
    },
    "wechat_agent_variables_invalid": {
        "en": "Check the Agent input variables, including required values, types and limits.",
        "zh": "请检查 Agent 输入变量的必填项、类型和取值限制。",
    },
    "wechat_agent_video_unsupported": {
        "en": "Video input requires an Agent with vision support and a configured speech recognition model for its audio.",
        "zh": "视频输入需要 Agent 支持视觉识别；有音轨时还需要配置语音识别模型。",
    },
    "wechat_agent_vision_required": {
        "en": "This Agent's chat model does not support image input.",
        "zh": "此 Agent 的聊天模型不支持图片输入。",
    },
    "wechat_already_connected": {
        "en": "WeChat reports an existing connection but did not issue credentials. Disconnect the previous authorization in WeChat, then authorize again.",
        "zh": "微信提示已有连接，但未返回授权凭据。请在微信中断开原授权后重新连接。",
    },
    "wechat_article_blocked": {
        "en": "The article requires verification or cannot be accessed. Its verification page was not collected.",
        "zh": "文章需要验证或无法访问，未将验证提示页加入知识库。",
    },
    "wechat_authorization_expired": {
        "en": "WeChat authorization expired. Authorize again in personal settings.",
        "zh": "微信授权已失效，请在个人设置中重新授权。",
    },
    "wechat_binary_content": {
        "en": "The file contents do not match the declared document format.",
        "zh": "文件内容与声明的文档格式不符。",
    },
    "wechat_binding_disconnected": {
        "en": "The WeChat connection has been disconnected.",
        "zh": "微信连接已断开。",
    },
    "wechat_binding_not_found": {
        "en": "WeChat connection not found.",
        "zh": "微信连接不存在。",
    },
    "wechat_connection_failed": {
        "en": "Unable to connect to WeChat. Check the deployment network and try again.",
        "zh": "无法连接微信，请检查部署网络后重试。",
    },
    "wechat_empty_content": {
        "en": "No usable content was extracted; the item was not indexed.",
        "zh": "未提取到有效内容，该项未建立索引。",
    },
    "wechat_ffmpeg_required": {
        "en": "Audio/video collection requires ffmpeg and ffprobe on the knowledge worker.",
        "zh": "音视频采集需要在知识库处理进程中安装 ffmpeg 和 ffprobe。",
    },
    "wechat_identity_in_use": {
        "en": "This WeChat identity is already connected to another platform account.",
        "zh": "该微信身份已连接到另一个平台账户。",
    },
    "wechat_index_failed": {
        "en": "Content extraction completed but indexing failed. Check the knowledge base embedding configuration.",
        "zh": "内容已提取，但索引失败，请检查知识库的嵌入模型配置。",
    },
    "wechat_item_completed": {"en": "Indexed", "zh": "已索引"},
    "wechat_item_duplicate": {"en": "Already collected", "zh": "已收录"},
    "wechat_item_error": {"en": "Failed", "zh": "失败"},
    "wechat_item_pending": {"en": "Processing", "zh": "处理中"},
    "wechat_kb_inactive": {
        "en": "The knowledge base is not active. Choose another target.",
        "zh": "知识库未启用，请选择其他目标。",
    },
    "wechat_login_limit": {
        "en": "Too many pending authorizations. Wait for an existing QR code to expire.",
        "zh": "待确认授权过多，请等待已有二维码过期后重试。",
    },
    "wechat_login_not_found": {
        "en": "WeChat authorization session not found.",
        "zh": "微信授权会话不存在。",
    },
    "wechat_media_conversion_failed": {
        "en": "Unable to decode this media file. Check its encoding and try again.",
        "zh": "无法解码该媒体文件，请检查编码后重试。",
    },
    "wechat_media_duration": {
        "en": "The media duration could not be read or exceeds the 30-minute limit.",
        "zh": "无法读取媒体时长，或已超过 30 分钟限制。",
    },
    "wechat_model_unavailable": {
        "en": "The recognition model is unavailable or is not authorized for this team.",
        "zh": "识别模型不可用或未获得目标团队授权。",
    },
    "wechat_processing_failed": {
        "en": "This item could not be processed. Check its format and recognition configuration.",
        "zh": "无法处理该项，请检查文件格式和识别配置。",
    },
    "wechat_purpose_busy": {
        "en": "A task is still active. Wait for it to finish, or stop the Agent task before changing the purpose.",
        "zh": "仍有任务在处理，请等待完成，或停止 Agent 任务后再切换用途。",
    },
    "wechat_reply_heading": {
        "en": "Knowledge collection: {name}",
        "zh": "知识库采集：{name}",
    },
    "wechat_stt_required": {
        "en": "Configure a team-authorized speech recognition model for this connection to collect audio.",
        "zh": "采集音频需要为该连接配置团队已授权的语音识别模型。",
    },
    "wechat_target_unavailable": {
        "en": "Collection stopped because the target knowledge base is no longer writable. Update the binding in personal settings.",
        "zh": "目标知识库已无写权限，采集已停止，请在个人设置中修改绑定。",
    },
    "wechat_text_encoding": {
        "en": "Text documents must use UTF-8 encoding. Convert the file before collecting it.",
        "zh": "文本文件需要使用 UTF-8 编码，请转换后再采集。",
    },
    "wechat_type_unsupported": {
        "en": "This message or file format is not supported for knowledge collection.",
        "zh": "该消息或文件格式暂不支持知识库采集。",
    },
    "wechat_url_invalid": {
        "en": "The article URL is invalid or too long.",
        "zh": "文章链接无效或过长。",
    },
    "wechat_vision_required": {
        "en": "Configure a team-authorized vision model for this connection to collect images or video.",
        "zh": "采集图片或视频需要为该连接配置团队已授权的视觉模型。",
    },
    "welcome_message": {"en": "Welcome to Clouisle API", "zh": "欢迎使用 Clouisle API"},
    "wildcard_permission_superuser_only": {
        "en": "Only a superuser can grant the wildcard permission",
        "zh": "只有超级管理员可以授予通配符权限",
    },
    "workflow_access_denied": {
        "en": "You do not have access to this workflow",
        "zh": "您无权访问此工作流",
    },
    "workflow_approval_inside_container": {
        "en": "A tool approval cannot pause a run inside an iteration/loop body",
        "zh": "迭代/循环节点内部无法通过工具审批暂停运行",
    },
    "workflow_approval_pending": {"en": "Awaiting approval", "zh": "等待审批"},
    "workflow_approval_rejected": {"en": "Approval was rejected", "zh": "审批未通过"},
    "workflow_auto_saved_before_restore": {
        "en": "Auto-saved before restoring to v{version}",
        "zh": "恢复到 v{version} 前自动保存",
    },
    "workflow_cache_cleared_entries": {
        "en": "Cleared {count} cache entries",
        "zh": "已清除 {count} 条缓存记录",
    },
    "workflow_copy_suffix": {"en": "{name} (Copy)", "zh": "{name} (副本)"},
    "workflow_created": {"en": "Workflow created successfully", "zh": "工作流创建成功"},
    "workflow_debug_started": {
        "en": "Workflow debug started",
        "zh": "工作流调试已开始",
    },
    "workflow_deleted": {"en": "Workflow deleted successfully", "zh": "工作流删除成功"},
    "workflow_duplicated": {
        "en": "Workflow duplicated successfully",
        "zh": "工作流复制成功",
    },
    "workflow_execution_error": {
        "en": "Workflow execution error",
        "zh": "工作流执行错误",
    },
    "workflow_invalid_json_object": {
        "en": "The model did not return a valid JSON object",
        "zh": "模型未返回有效的 JSON 对象",
    },
    "workflow_media_invalid_mode": {
        "en": "Select image or video generation mode in the media generation node",
        "zh": "请在媒体生成节点中选择图片或视频生成模式",
    },
    "workflow_media_model_not_found": {
        "en": "The model selected in the media generation node no longer exists; select an available model",
        "zh": "媒体生成节点中选择的模型已不存在，请重新选择可用模型",
    },
    "workflow_media_model_required": {
        "en": "Select a model in the media generation node before running the workflow",
        "zh": "请先在媒体生成节点中选择模型，再运行工作流",
    },
    "workflow_media_prompt_required": {
        "en": "Enter a prompt in the media generation node before running the workflow",
        "zh": "请先在媒体生成节点中填写提示词，再运行工作流",
    },
    "workflow_name_exists": {
        "en": "Workflow with this name already exists",
        "zh": "该工作流名称已存在",
    },
    "workflow_not_found": {"en": "Workflow not found", "zh": "工作流未找到"},
    "workflow_not_published": {"en": "Workflow is not published", "zh": "工作流未发布"},
    "workflow_pause_already_submitted": {
        "en": "You have already submitted a decision for this request",
        "zh": "你已为此请求提交过处理决定",
    },
    "workflow_pause_inside_container": {
        "en": "Pause nodes are not allowed inside iteration/loop bodies",
        "zh": "暂停节点不允许放在迭代/循环节点内部",
    },
    "workflow_pause_invalid_approvers": {
        "en": "Invalid approvers (must be active members of this team): {users}",
        "zh": "无效的处理人（必须是本团队的活跃成员）：{users}",
    },
    "workflow_pause_invalid_values": {
        "en": "Submitted pause variables do not match the requested schema",
        "zh": "提交的暂停变量不符合请求的类型约束",
    },
    "workflow_pause_not_approver": {
        "en": "Only the configured approvers can handle this pause",
        "zh": "仅配置的处理人可以处理此暂停",
    },
    "workflow_pause_pending": {"en": "Awaiting external input", "zh": "等待外部输入"},
    "workflow_pause_request_not_found": {
        "en": "Workflow pause request not found",
        "zh": "未找到工作流暂停请求",
    },
    "workflow_pause_request_not_pending": {
        "en": "Workflow pause request is no longer pending",
        "zh": "工作流暂停请求不再处于等待状态",
    },
    "workflow_pause_submitted": {
        "en": "Pause variables submitted",
        "zh": "暂停变量已提交",
    },
    "workflow_pause_submitted_partial": {
        "en": "Your decision was recorded; the workflow resumes once all approvers approve",
        "zh": "已记录你的处理决定，所有处理人都通过后工作流才会继续执行",
    },
    "workflow_published": {
        "en": "Workflow published successfully",
        "zh": "工作流发布成功",
    },
    "workflow_published_version_desc": {"en": "Published version", "zh": "发布版本"},
    "workflow_restored_from_version": {
        "en": "Restored from v{version}",
        "zh": "从 v{version} 恢复",
    },
    "workflow_run_cancelled": {
        "en": "Workflow run cancelled",
        "zh": "工作流运行已取消",
    },
    "workflow_run_deleted": {
        "en": "Workflow run deleted successfully",
        "zh": "工作流运行记录删除成功",
    },
    "workflow_run_not_cancellable": {
        "en": "Workflow run cannot be cancelled",
        "zh": "工作流运行无法取消",
    },
    "workflow_run_not_found": {
        "en": "Workflow run not found",
        "zh": "工作流运行记录未找到",
    },
    "workflow_run_not_found_after_execution": {
        "en": "Run not found after execution",
        "zh": "执行后未找到运行记录",
    },
    "workflow_run_not_waiting": {
        "en": "Workflow run is not waiting for input",
        "zh": "工作流运行未处于等待输入状态",
    },
    "workflow_run_started": {"en": "Workflow run started", "zh": "工作流运行已开始"},
    "workflow_run_stats_fetched": {
        "en": "Workflow run statistics fetched successfully",
        "zh": "工作流运行统计获取成功",
    },
    "workflow_runs_fetched": {
        "en": "Workflow runs fetched successfully",
        "zh": "工作流运行记录获取成功",
    },
    "workflow_template_access_denied": {
        "en": "You do not have permission to access this workflow template",
        "zh": "您没有权限访问此工作流模板",
    },
    "workflow_template_delete_failed": {
        "en": "Failed to delete workflow template",
        "zh": "删除工作流模板失败",
    },
    "workflow_template_instantiate_failed": {
        "en": "Failed to instantiate workflow template",
        "zh": "实例化工作流模板失败",
    },
    "workflow_template_not_found": {
        "en": "Workflow template not found",
        "zh": "工作流模板未找到",
    },
    "workflow_template_rating_failed": {
        "en": "Failed to submit workflow template rating",
        "zh": "提交工作流模板评分失败",
    },
    "workflow_triggered": {
        "en": "Workflow triggered successfully",
        "zh": "工作流触发成功",
    },
    "workflow_unpublished": {
        "en": "Workflow unpublished successfully",
        "zh": "工作流已取消发布",
    },
    "workflow_updated": {"en": "Workflow updated successfully", "zh": "工作流更新成功"},
    "workflow_validation_failed_with_errors": {
        "en": "Workflow validation failed: {errors}",
        "zh": "工作流校验失败：{errors}",
    },
    "workflow_validation_no_answer_node": {
        "en": "No answer (output) node found",
        "zh": "未找到输出（answer）节点",
    },
    "workflow_validation_no_start_node": {
        "en": "No start node found",
        "zh": "未找到开始节点",
    },
    "workflow_validation_node_no_upstream": {
        "en": "Node {node_id} has no upstream connections",
        "zh": "节点 {node_id} 没有上游连接",
    },
    "workflow_version_created": {
        "en": "Workflow version created successfully",
        "zh": "工作流版本创建成功",
    },
    "workflow_version_diff_not_found": {
        "en": "Workflow version diff not found",
        "zh": "未找到工作流版本差异",
    },
    "workflow_version_not_found": {
        "en": "Workflow version not found",
        "zh": "工作流版本未找到",
    },
    "workflow_version_restored": {
        "en": "Workflow version restored successfully",
        "zh": "工作流版本恢复成功",
    },
}
