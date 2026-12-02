import asyncio
import contextlib
import json
import logging
import time
import traceback

from fastapi import FastAPI, Request, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1.api import api_router
from app.core.config import API_V1_PREFIX, settings
from app.api.v1.endpoints.chat_share import router as chat_share_router
from app.api.v1.endpoints.internal_uploads import router as internal_uploads_router
from app.core.init_data import init_db
from app.core.i18n import (
    set_language,
    t,
    get_code_message,
    has_translation,
    get_language,
    get_default_language,
)
from app.core.redis import close_redis
from app.schemas.response import success, error, ResponseCode, BusinessError

# Import celery app to ensure tasks are bound correctly when API sends tasks
from app.core.celery import celery_app  # noqa: F401

# Register builtin tools
from app.llm.tools.builtin import register_all_builtin_tools

register_all_builtin_tools()

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


async def cleanup_expired_clouisle_import_sessions_loop() -> None:
    from app.services.clouisle_package import ClouislePackageService

    while True:
        try:
            cleaned = await ClouislePackageService.cleanup_expired_sessions()
            if cleaned:
                logger.info("Cleaned %s expired Clouisle import sessions", cleaned)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("Clouisle import session cleanup failed: %s", e)
        await asyncio.sleep(SESSION_CLEANUP_INTERVAL_SECONDS)


SESSION_CLEANUP_INTERVAL_SECONDS = 60 * 30


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for database initialization and cleanup"""
    from tortoise import Tortoise

    # Initialize Tortoise connection with global fallback enabled
    await Tortoise.init(
        db_url=settings.DATABASE_URL,
        modules={"models": ["app.models"]},
        _enable_global_fallback=True,  # Enable global state for compatibility
    )
    from app.core.integration_migration import (
        initialize_integrations,
        migrate_integration_schema,
    )

    # Authentication configuration must be migrated before ORM schema generation.
    # Fail startup on a failed cutover rather than serving split configuration.
    await migrate_integration_schema()
    from app.core.tool_policy_migration import migrate_tool_policy_schema

    await migrate_tool_policy_schema()

    # API-key identity columns must exist before any ORM read of AgentRun or
    # ToolExecution. Existing databases are altered in place; the columns stay
    # nullable so an old pod can keep writing during a rolling deploy.
    from app.core.api_key_approval_migration import migrate_api_key_approval_schema

    await migrate_api_key_approval_schema()

    # Run migrations BEFORE generating schemas
    from app.core.init_data import (
        init_agent_tools_credentials,
        init_agent_powered_by_text,
        init_agent_attachment_fields,
        init_user_locale_field,
        fix_cascade_delete_policies,
        init_workflow_visibility_field,
        init_retired_workflow_policy_defaults,
        init_agent_visibility_values,
        init_agent_streaming_config,
        init_agent_context_compression_config,
        init_message_manual_stop_field,
        init_message_first_token_field,
        init_message_round_fields,
        init_message_branch_parent_field,
        init_message_history_index,
        init_feishu_placeholder_emails,
        init_conversation_context_summary_columns,
        init_conversation_memory_watermark_column,
        init_assets_tables,
        init_im_rich_media_columns,
        init_agent_run_fields,
        init_observability_run_error_index,
        init_observability_tool_payload_table,
        init_observability_trajectory_table,
        init_observability_run_fields,
        init_agent_user_input_request,
        init_agent_hide_tool_calls_field,
        init_agent_hide_message_actions_reasoning_fields,
        init_agent_enable_citations_field,
        init_agent_hide_artifact_list_field,
        init_agent_memory_fields,
        init_memory_tables,
        init_agent_media_generation_fields,
        init_password_expiration,
        init_permission_is_system_field,
        init_user_approval_status_field,
        init_totp_fields,
        init_agent_kb_search_mode,
        init_chunk_status,
        init_embed_config,
        init_workflow_run_page_config,
        init_workflow_pause_requests_table,
        drop_model_provider_uniqueness,
        migrate_model_input_modalities,
        revert_channel_id_to_model_id,
        init_kb_rerank_fields,
        init_kb_visibility_fields,
        init_tool_visibility_fields,
        init_tool_database_config,
        init_tool_type_field,
        init_skills_table,
        init_clouisle_import_sessions_table,
        init_postgres_lexical_search,
        drop_obsolete_retrieval_evaluation_tables,
    )

    try:
        await init_user_locale_field()
    except Exception as e:
        logger.warning(f"User locale migration failed: {e}")

    try:
        await init_agent_attachment_fields()
    except Exception as e:
        logger.warning(f"Agent attachment migration failed: {e}")
    try:
        await init_agent_tools_credentials()
    except Exception as e:
        logger.warning(f"Agent tools_credentials migration failed: {e}")

    try:
        await init_agent_powered_by_text()
    except Exception as e:
        logger.warning(f"Agent powered_by_text migration failed: {e}")
    try:
        await init_tool_database_config()
    except Exception as e:
        logger.warning(f"Tool database_config migration failed: {e}")
    try:
        await init_tool_type_field()
    except Exception as e:
        logger.warning(f"Tool type migration failed: {e}")

    try:
        await fix_cascade_delete_policies()
    except Exception as e:
        logger.warning(f"CASCADE delete policies migration failed: {e}")

    try:
        await init_workflow_visibility_field()
    except Exception as e:
        logger.warning(f"Workflow visibility migration failed: {e}")

    try:
        await init_agent_visibility_values()
    except Exception as e:
        logger.warning(f"Agent visibility normalization failed: {e}")

    try:
        await init_agent_streaming_config()
    except Exception as e:
        logger.warning(f"Agent streaming_config migration failed: {e}")

    try:
        await init_agent_context_compression_config()
    except Exception as e:
        logger.warning(f"Agent context_compression_config migration failed: {e}")

    try:
        await init_message_manual_stop_field()
    except Exception as e:
        logger.warning(f"Message manual stop migration failed: {e}")

    try:
        await init_message_first_token_field()
    except Exception as e:
        logger.warning(f"Message first token migration failed: {e}")

    try:
        await init_message_round_fields()
    except Exception as e:
        logger.warning(f"Message round metadata migration failed: {e}")

    try:
        await init_message_branch_parent_field()
    except Exception as e:
        logger.warning(f"Message branch parent migration failed: {e}")

    try:
        await init_feishu_placeholder_emails()
    except Exception as e:
        logger.warning(f"Feishu placeholder email migration failed: {e}")

    try:
        await init_message_history_index()
    except Exception as e:
        logger.warning(f"Message history index migration failed: {e}")

    try:
        await init_conversation_context_summary_columns()
    except Exception as e:
        logger.warning(f"Conversation context summary migration failed: {e}")

    try:
        await init_conversation_memory_watermark_column()
    except Exception as e:
        logger.warning(f"Conversation memory watermark migration failed: {e}")

    try:
        await init_agent_run_fields()
    except Exception:
        logger.exception(
            "AgentRun fields migration failed; refusing to start with an incompatible schema"
        )
        raise

    try:
        await init_agent_user_input_request()
    except Exception as e:
        logger.warning(f"Agent user input request migration failed: {e}")

    try:
        await init_agent_hide_tool_calls_field()
    except Exception as e:
        logger.warning(f"Agent hide_tool_calls migration failed: {e}")

    try:
        await init_agent_hide_message_actions_reasoning_fields()
    except Exception as e:
        logger.warning(
            f"Agent hide_message_actions/hide_reasoning migration failed: {e}"
        )
    try:
        await init_agent_enable_citations_field()
    except Exception as e:
        logger.warning(f"Agent enable_citations migration failed: {e}")

    # Agent APIs require this column, so do not serve an incompatible schema.
    await init_agent_hide_artifact_list_field()

    try:
        await init_memory_tables()
    except Exception as e:
        logger.warning(f"Memory tables migration failed: {e}")

    try:
        await init_agent_memory_fields()
    except Exception as e:
        logger.warning(f"Agent memory fields migration failed: {e}")
    try:
        await init_agent_media_generation_fields()
    except Exception as e:
        logger.warning(f"Agent media generation fields migration failed: {e}")

    try:
        await init_password_expiration()
    except Exception as e:
        logger.warning(f"Password expiration migration failed: {e}")

    try:
        await init_user_approval_status_field()
    except Exception as e:
        logger.warning(f"User approval_status migration failed: {e}")

    try:
        await init_totp_fields()
    except Exception as e:
        logger.warning(f"TOTP fields migration failed: {e}")

    try:
        await init_assets_tables()
    except Exception as e:
        logger.warning(f"Asset table migration failed: {e}")

    try:
        await init_permission_is_system_field()
    except Exception as e:
        logger.warning(f"Permission is_system field migration failed: {e}")

    try:
        await init_agent_kb_search_mode()
    except Exception as e:
        logger.warning(f"Agent KB search_mode field migration failed: {e}")

    try:
        await init_chunk_status()
    except Exception as e:
        logger.warning(f"Chunk status fields migration failed: {e}")

    try:
        await init_embed_config()
    except Exception as e:
        logger.warning(f"Embed config migration failed: {e}")

    try:
        await init_workflow_run_page_config()
    except Exception as e:
        logger.warning(f"Workflow run-page config migration failed: {e}")

    try:
        await revert_channel_id_to_model_id()
    except Exception as e:
        logger.warning(f"channel_id revert migration failed: {e}")

    try:
        await drop_model_provider_uniqueness()
    except Exception as e:
        logger.warning(f"Model provider uniqueness migration failed: {e}")

    await migrate_model_input_modalities()
    try:
        await init_kb_rerank_fields()
    except Exception as e:
        logger.warning(f"Knowledge base rerank migration failed: {e}")

    try:
        await init_kb_visibility_fields()
    except Exception as e:
        logger.warning(f"Knowledge base visibility migration failed: {e}")
    try:
        await init_tool_visibility_fields()
    except Exception as e:
        logger.warning(f"Tool visibility migration failed: {e}")

    try:
        await init_skills_table()
    except Exception as e:
        logger.warning(f"Skills table migration failed: {e}")

    try:
        await init_clouisle_import_sessions_table()
    except Exception as e:
        logger.warning(f"Clouisle import sessions table migration failed: {e}")

    try:
        await drop_obsolete_retrieval_evaluation_tables()
    except Exception as e:
        logger.warning(f"Retrieval evaluation table cleanup failed: {e}")

    await init_observability_run_fields()
    try:
        await init_observability_tool_payload_table()
    except Exception as e:
        logger.warning(f"Observability tool payload table migration failed: {e}")
    try:
        await init_observability_trajectory_table()
    except Exception as e:
        logger.warning(f"Observability trajectory table migration failed: {e}")
    from app.core.sso_link_migration import migrate_sso_link_sessions

    await migrate_sso_link_sessions()

    # Existing policy columns are retained for rollback, but the ORM no longer
    # supplies their values on insert. Refuse to serve if compatibility fails.
    await init_retired_workflow_policy_defaults()

    # Existing history tables need the credential columns before Tortoise
    # creates the indexes that reference them. Fresh tables can be skipped.
    from app.core.execution_history_migration import migrate_execution_history_schema

    await migrate_execution_history_schema()

    # Generate schemas
    await Tortoise.generate_schemas()

    try:
        await init_workflow_pause_requests_table()
    except Exception as e:
        logger.warning(f"Workflow pause requests table migration failed: {e}")

    try:
        await init_im_rich_media_columns()
    except Exception as e:
        logger.warning(f"IM rich-media columns migration failed: {e}")

    # Retired designated-user/team-role approval gates can never become caller
    # confirmation or an implicit allow. Preserve every policy and historical
    # row, but cancel unstarted executions atomically so an old gate cannot
    # approve work after the cutover. Fatal on failure: a partially migrated
    # deployment could still let an external audience approve an execution.
    from app.core.tool_approval_caller_migration import (
        migrate_caller_only_tool_confirmation,
    )

    caller_only_migration = await migrate_caller_only_tool_confirmation()
    if (
        caller_only_migration["executions_cancelled"]
        or caller_only_migration["tools_with_legacy_gates"]
    ):
        logger.warning(
            "Caller-only tool confirmation cutover: %s; policies are preserved "
            "and must be reconfigured to caller confirmation",
            caller_only_migration,
        )

    # Removing the site/team/entrypoint layers must not silently relax an
    # unstarted execution that froze one of them: the cutover cancels those
    # rows with binding_changed instead of executing them under tool-only
    # rules. Duplicate runs are no-ops.
    from app.core.tool_approval_policy_cutover import (
        migrate_removed_approval_policy_layers,
    )

    policy_layer_cutover = await migrate_removed_approval_policy_layers()
    if policy_layer_cutover["executions_cancelled"]:
        logger.warning(
            "Removed approval policy layer cutover cancelled %s unstarted "
            "execution(s) bound to retired layers",
            policy_layer_cutover["executions_cancelled"],
        )

    # One-way cutover of legacy custom database tools. It must run before any
    # code loads a Tool row (the retired enum value is cleared inside), and
    # before the legacy secret migration, which otherwise would only see the
    # old database_config. A failure is fatal: losing a credential silently is
    # worse than stopping the release.
    from app.core.database_tool_migration import migrate_custom_database_tools

    database_tool_migration = await migrate_custom_database_tools()
    if database_tool_migration["tools"]:
        logger.info(
            "Legacy database tools migrated to builtin tools: %s",
            database_tool_migration,
        )
    try:
        from app.core.tool_policy_migration import (
            apply_tool_connection_constraints,
        )

        await apply_tool_connection_constraints()
    except Exception as e:
        logger.warning(f"Tool connection constraint migration failed: {e}")

    # Fail startup rather than dropping plaintext credentials that cannot be
    # migrated safely. Migrated non-web_search ToolConfig rows are deleted with
    # their connection; a global (teamless) row fails closed and must be
    # assigned to an explicit team with the migration CLI.
    from app.core.tool_secret_migration import migrate_legacy_tool_secrets

    await migrate_legacy_tool_secrets()
    from app.core.wechat_migration import migrate_wechat_knowledge_schema

    await migrate_wechat_knowledge_schema()
    from app.core.feishu_agent_migration import migrate_feishu_agent_selection

    await migrate_feishu_agent_selection()
    from app.core.integration_delivery_migration import migrate_integration_deliveries

    await migrate_integration_deliveries()
    from app.core.web_search_migration import migrate_site_web_search

    await migrate_site_web_search()
    await initialize_integrations()
    try:
        await init_observability_run_error_index()
    except Exception as e:
        logger.warning(f"Observability run index migration failed: {e}")

    # pg_search depends on the authoritative knowledge tables above. Detect and
    # initialize it on the first startup; validate it on every later startup.
    await init_postgres_lexical_search()

    # Initialize default data
    try:
        await init_db()
    except Exception as e:
        logger.error(f"Error seeding data: {e}")

    from app.services.tool_approval_notifications import (
        backfill_pending_workflow_approval_messages,
    )

    try:
        await backfill_pending_workflow_approval_messages()
    except Exception:
        logger.exception("Failed to backfill pending workflow approval messages")

    # Validate upload storage after site settings are initialized.
    from app.api.v1.endpoints.upload import validate_upload_storage_config

    await validate_upload_storage_config()

    from app.services.observability_maintenance import observability_maintenance_loop
    from app.services.observability_instances import ApiInstanceReporter

    observability_task = asyncio.create_task(observability_maintenance_loop())
    cleanup_task = asyncio.create_task(cleanup_expired_clouisle_import_sessions_loop())
    instance_task = asyncio.create_task(ApiInstanceReporter().run())

    try:
        yield
    finally:
        instance_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await instance_task
    observability_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await observability_task

    cleanup_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await cleanup_task

    from app.services.retrieval import cleanup_background_tasks

    await cleanup_background_tasks()

    # Cleanup
    await Tortoise.close_connections()
    await close_redis()


# Fixed product title; branding is not operator-configurable.
PRODUCT_TITLE = "Clouisle"

# Update app to use custom lifespan
app = FastAPI(
    title=PRODUCT_TITLE,
    openapi_url=f"{API_V1_PREFIX}/openapi.json",
    lifespan=lifespan,
)


# 自定义验证错误处理器
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """
    将 Pydantic 验证错误转换为统一响应格式，并返回字段级别的错误
    """
    errors: dict[str, list[str]] = {}
    for err in exc.errors():
        # loc 是一个 tuple，如 ('body', 'email') 或 ('body', 'user', 'email')
        loc = err.get("loc", ())
        # 跳过 'body' 前缀，获取字段名
        field_parts = [str(part) for part in loc if part != "body"]
        field = ".".join(field_parts) if field_parts else "unknown"

        # 获取错误消息；只有在确认为翻译 key 时才翻译，否则回退到统一文案
        raw_msg = err.get("msg", "validation_error")
        if isinstance(raw_msg, str) and has_translation(raw_msg):
            msg = t(raw_msg)
        else:
            msg = t("validation_error")

        # 如果同一字段有多个错误，用列表存储
        if field not in errors:
            errors[field] = []
        errors[field].append(msg)

    return JSONResponse(
        status_code=422,
        content=error(
            code=ResponseCode.VALIDATION_ERROR,
            msg=t("validation_error"),
            data={"errors": errors},
        ),
    )


# 自定义业务异常处理器
@app.exception_handler(BusinessError)
async def business_exception_handler(request: Request, exc: BusinessError):
    """
    将 BusinessError 转换为统一响应格式
    """
    # 获取消息
    if exc.msg:
        msg = exc.msg
    elif exc.msg_key:
        msg = t(exc.msg_key, **exc.kwargs)
    elif isinstance(exc.code, ResponseCode):
        msg = get_code_message(exc.code)
    else:
        msg = t("unknown_error")

    return JSONResponse(
        status_code=exc.status_code,
        content=error(
            code=exc.code,
            msg=msg,
            data=exc.data,
        ),
    )


# 自定义 HTTP 异常处理器
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """
    将 HTTPException 转换为统一响应格式
    """
    # 根据状态码映射到响应码
    code_map = {
        400: ResponseCode.UNKNOWN_ERROR,
        401: ResponseCode.UNAUTHORIZED,
        403: ResponseCode.PERMISSION_DENIED,
        404: ResponseCode.NOT_FOUND,
    }
    response_code = code_map.get(exc.status_code, ResponseCode.UNKNOWN_ERROR)

    current_lang = get_language()
    if isinstance(exc.detail, str) and has_translation(exc.detail, current_lang):
        msg = t(exc.detail, lang=current_lang)
    elif isinstance(response_code, ResponseCode):
        msg = get_code_message(response_code, lang=current_lang)
    else:
        msg = t("unknown_error", lang=current_lang)

    return JSONResponse(
        status_code=exc.status_code,
        content=error(
            code=response_code,
            msg=msg,
        ),
    )


# Logging middleware to log request and response
class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start_time = time.time()

        # 获取请求信息
        method = request.method
        url = str(request.url)
        # 优先从 X-Forwarded-For / X-Real-IP 获取真实客户端 IP（支持代理透传）
        forwarded_for = request.headers.get("x-forwarded-for")
        real_ip = request.headers.get("x-real-ip")
        if forwarded_for:
            client_ip = forwarded_for.split(",")[0].strip()
        elif real_ip:
            client_ip = real_ip.strip()
        elif request.client:
            client_ip = request.client.host
        else:
            client_ip = "unknown"

        # 检查是否是流式请求（SSE）
        is_stream_request = "/stream" in url or "/chat" in url

        # 读取请求体（只对 POST/PUT/PATCH 请求，且非流式请求）
        request_body = None
        if method in ["POST", "PUT", "PATCH"] and not is_stream_request:
            try:
                body_bytes = await request.body()
                if body_bytes:
                    content_type = request.headers.get("content-type", "")
                    if "application/json" in content_type:
                        request_body = json.loads(body_bytes.decode("utf-8"))
                        # 隐藏敏感字段
                        if isinstance(request_body, dict):
                            request_body = {
                                k: "***"
                                if k in ["password", "token", "secret", "verify_code"]
                                else v
                                for k, v in request_body.items()
                            }
                    elif "form" in content_type:
                        request_body = "<form-data>"
            except Exception:
                request_body = "<parse-error>"

        # 打印请求日志
        if not is_stream_request:
            logger.info(f">>> {method} {url} | IP: {client_ip}")
            if request_body:
                logger.info(
                    f"    Request Body: {json.dumps(request_body, ensure_ascii=False)}"
                )

        # 处理请求
        try:
            response = await call_next(request)

            # 计算耗时
            duration = time.time() - start_time

            # 对于流式响应，直接返回不做任何处理
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" in content_type or is_stream_request:
                logger.info(
                    f"<<< {method} {url} | Status: {response.status_code} | Stream started"
                )
                return response

            # 对于错误响应（4xx, 5xx），读取并打印响应内容
            response_body = None
            if response.status_code >= 400:
                # 读取响应体
                response_body_bytes = b""
                async for chunk in response.body_iterator:
                    response_body_bytes += chunk

                try:
                    response_body = json.loads(response_body_bytes.decode("utf-8"))
                except Exception:
                    response_body = response_body_bytes.decode(
                        "utf-8", errors="replace"
                    )

                # 重新创建响应（因为body_iterator已被消费）
                from starlette.responses import Response as StarletteResponse

                response = StarletteResponse(
                    content=response_body_bytes,
                    status_code=response.status_code,
                    headers=dict(response.headers),
                    media_type=response.media_type,
                )

            # 打印响应日志
            if response.status_code >= 400:
                logger.warning(
                    f"<<< {method} {url} | Status: {response.status_code} | Duration: {duration:.3f}s"
                )
                if response_body:
                    logger.warning(
                        f"    Response Body: {json.dumps(response_body, ensure_ascii=False) if isinstance(response_body, (dict, list)) else response_body}"
                    )
            else:
                logger.info(
                    f"<<< {method} {url} | Status: {response.status_code} | Duration: {duration:.3f}s"
                )

            return response

        except Exception as e:
            # 计算耗时
            duration = time.time() - start_time

            # 打印错误日志
            logger.error(f"<<< {method} {url} | Error | Duration: {duration:.3f}s")
            logger.error(f"    Exception: {str(e)}")
            logger.error(f"    Traceback:\n{traceback.format_exc()}")

            # 返回错误响应
            return JSONResponse(
                status_code=500,
                content={"code": -1, "data": None, "msg": t("internal_server_error")},
            )


# Language middleware to set language from Accept-Language header
class LanguageMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        header_lang = request.headers.get("X-Language") or request.headers.get(
            "Accept-Language"
        )
        if header_lang:
            lang = header_lang.split(",")[0].split(";")[0].strip()
            set_language(lang)
        else:
            set_language(await get_default_language())
        response = await call_next(request)
        return response


# Embed security headers middleware - allow iframe embedding for /api/v1/embed/ routes
class EmbedHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        is_embed_path = request.url.path.startswith(f"{API_V1_PREFIX}/embed/")
        if is_embed_path and request.method == "OPTIONS":
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": request.headers.get(
                        "access-control-request-headers", "*"
                    ),
                    "Access-Control-Max-Age": "600",
                },
            )

        response = await call_next(request)
        if is_embed_path:
            # Remove X-Frame-Options to allow iframe embedding
            if "x-frame-options" in response.headers:
                del response.headers["x-frame-options"]
            # Allow embedding from any origin (domain check is done at API level)
            response.headers["Content-Security-Policy"] = "frame-ancestors *"
            response.headers["Access-Control-Allow-Origin"] = "*"
        return response


# Set all CORS enabled origins (must be added before other middlewares)
if settings.BACKEND_CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            str(origin).rstrip("/") for origin in settings.BACKEND_CORS_ORIGINS
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.add_middleware(LanguageMiddleware)
app.add_middleware(LoggingMiddleware)
app.add_middleware(EmbedHeadersMiddleware)

app.include_router(api_router, prefix=API_V1_PREFIX)
# Public chat links render the static SPA shell with per-Agent share metadata.
app.include_router(chat_share_router, prefix="/chat", tags=["chat-share"])
# Internal upload gateway for worker -> api file access. Mounted outside
# /api so the Ingress does not expose it publicly; authentication is
# enforced by the dependency on every request.
app.include_router(internal_uploads_router, prefix="/internal")


@app.get("/")
async def root():
    return success(msg_key="welcome_message")


@app.get(f"{API_V1_PREFIX}/health")
async def health():
    return success(data={"status": "healthy"})
