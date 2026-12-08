"""
Agent service for AI assistant functionality.

Provides chat functionality for agents with tools and knowledge bases.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any, TYPE_CHECKING, cast

from app.core.i18n import t
from app.llm import model_manager
from app.llm.capabilities import get_effective_input_capabilities
from app.services.error_messages import tool_error_message
from app.llm.types import (
    ContentPart,
    ContentType,
    ImageContent,
    Message,
    MessageRole,
    ToolDefinition,
    FunctionDefinition,
)
from app.models.agent import Agent, AgentKnowledgeBase, RAGMode
from app.models.tool import Tool
from app.schemas.response import BusinessError
from app.services.system_prompt import WORKFLOW_MODE, build_system_prompt
from app.utils.tool_output import get_tool_execution_payloads

if TYPE_CHECKING:
    from app.llm.types.chat import ToolCall

logger = logging.getLogger(__name__)

_PROVIDER_TOOL_CALL_METADATA = {"provider_id", "thought_signature"}


def _coerce_run_kind(value: Any):
    """Persisted durable run kinds only; unknown legacy values are AgentRuns."""
    from app.models.tool_approval import ExecutionRunKind

    try:
        return ExecutionRunKind(str(value))
    except (TypeError, ValueError):
        return ExecutionRunKind.AGENT


class AgentService:
    """
    Service for executing agent chat interactions.

    Supports:
    - Streaming and non-streaming responses
    - Tool calling with configurable iterations
    - RAG with knowledge bases
    """

    async def chat(
        self,
        agent: Agent,
        message: str,
        context: dict[str, Any] | None = None,
        user_id: str | None = None,
        max_turns: int = 10,
        conversation_history: list[dict] | None = None,
        user_locale: str | None = None,
        images: list[Any] | None = None,
        files: list[Any] | None = None,
        conversation_id: Any = None,
        workflow_run_id: Any = None,
    ) -> dict[str, Any]:
        """Execute a non-streaming chat and return normalized trace data."""
        images, files = await self._bind_scoped_attachments(
            agent=agent,
            images=images,
            files=files,
            user_id=user_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
        )
        messages = await self._build_messages(
            agent=agent,
            message=message,
            context=context,
            conversation_history=conversation_history,
            user_locale=user_locale,
            images=images,
            files=files,
            user_id=user_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
        )
        team_id = str(agent.team_id) if agent.team_id else None
        model_id = await self._resolve_model_id(agent)
        tools = await self._get_agent_tools(agent, user_id=user_id)
        discovery = await self._build_tool_discovery(tools, agent, user_id)
        response_text = ""
        tool_calls: list[dict[str, Any]] = []
        dialogue: list[dict[str, Any]] = []
        artifacts: list[Any] = []
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        for current_turn in range(1, max_turns + 1):
            turn_tools = discovery.tools_for_turn() if discovery is not None else tools
            if team_id:
                response = await model_manager.team_chat(
                    team_id=team_id,
                    messages=cast(list[Any], messages),
                    tools=cast(Any, turn_tools or None),
                    model_id=model_id,
                    user_id=user_id,
                )
            else:
                response = await model_manager.chat(
                    messages=cast(list[Any], messages),
                    tools=cast(Any, turn_tools or None),
                    model_id=model_id,
                    user_id=user_id,
                )
            usage = getattr(response, "usage", None)
            if usage:
                total_usage["prompt_tokens"] += getattr(usage, "prompt_tokens", 0) or 0
                total_usage["completion_tokens"] += (
                    getattr(usage, "completion_tokens", 0) or 0
                )
                total_usage["total_tokens"] += getattr(usage, "total_tokens", 0) or 0
            response_tool_calls = getattr(response, "tool_calls", None) or []
            content = getattr(response, "content", None) or ""
            reasoning_content = getattr(response, "reasoning_content", None)
            if not response_tool_calls:
                response_text = content
                dialogue.append(
                    {
                        "role": "assistant",
                        "content": response_text,
                        "reasoning_content": reasoning_content,
                        "iteration": current_turn,
                    }
                )
                break
            normalized_calls = [
                tc.model_dump(
                    exclude_none=True, exclude=_PROVIDER_TOOL_CALL_METADATA
                )
                for tc in response_tool_calls
            ]
            tool_calls.extend(normalized_calls)
            dialogue.append(
                {
                    "role": "assistant",
                    "content": content,
                    "reasoning_content": reasoning_content,
                    "tool_calls": normalized_calls,
                    "iteration": current_turn,
                }
            )
            messages.append(
                Message(
                    role=MessageRole.ASSISTANT,
                    content=content,
                    reasoning_content=reasoning_content,
                    tool_calls=response_tool_calls,
                    provider_parts=getattr(response, "provider_parts", None),
                )
            )
            for tool_call in response_tool_calls:
                tool_kwargs: dict[str, Any] = {
                    "agent": agent,
                    "tool_call": tool_call,
                }
                if conversation_id is not None:
                    tool_kwargs["conversation_id"] = conversation_id
                if workflow_run_id is not None:
                    tool_kwargs["workflow_run_id"] = workflow_run_id
                if user_id is not None:
                    tool_kwargs["user_id"] = user_id
                tool_result = await self._execute_tool(
                    **tool_kwargs, tool_discovery=discovery
                )
                display_result, model_result = get_tool_execution_payloads(
                    tool_result, tool_call.function.name
                )
                artifacts.extend(self._extract_artifacts(tool_result))
                dialogue.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "tool_name": tool_call.function.name,
                        "content": display_result,
                        "iteration": current_turn,
                    }
                )
                messages.append(
                    Message(
                        role=MessageRole.TOOL,
                        content=model_result,
                        tool_call_id=tool_call.id,
                    )
                )
        return {
            "response": response_text,
            "tool_calls": tool_calls,
            "usage": total_usage,
            "dialogue": dialogue,
            "artifacts": artifacts,
        }

    async def chat_stream(
        self,
        agent: Agent,
        message: str,
        context: dict[str, Any] | None = None,
        user_id: str | None = None,
        max_turns: int = 10,
        conversation_history: list[dict] | None = None,
        user_locale: str | None = None,
        images: list[Any] | None = None,
        files: list[Any] | None = None,
        conversation_id: Any = None,
        workflow_run_id: Any = None,
    ) -> AsyncIterator[str | dict]:
        """Execute a streaming chat and yield normalized trace events."""
        images, files = await self._bind_scoped_attachments(
            agent=agent,
            images=images,
            files=files,
            user_id=user_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
        )
        messages = await self._build_messages(
            agent=agent,
            message=message,
            context=context,
            conversation_history=conversation_history,
            user_locale=user_locale,
            images=images,
            files=files,
            user_id=user_id,
            conversation_id=conversation_id,
            workflow_run_id=workflow_run_id,
        )
        team_id = str(agent.team_id) if agent.team_id else None
        model_id = await self._resolve_model_id(agent)
        tools = await self._get_agent_tools(agent, user_id=user_id)
        discovery = await self._build_tool_discovery(tools, agent, user_id)
        dialogue: list[dict[str, Any]] = []
        artifacts: list[Any] = []
        for current_turn in range(1, max_turns + 1):
            accumulated_content = ""
            accumulated_reasoning = ""
            accumulated_tool_calls = []
            accumulated_provider_parts = None
            final_usage = None
            turn_tools = discovery.tools_for_turn() if discovery is not None else tools
            stream = (
                model_manager.team_chat_stream(
                    team_id=team_id,
                    messages=cast(list[Any], messages),
                    tools=cast(Any, turn_tools or None),
                    model_id=model_id,
                    user_id=user_id,
                )
                if team_id
                else model_manager.chat_stream(
                    messages=cast(list[Any], messages),
                    tools=cast(Any, turn_tools or None),
                    model_id=model_id,
                    user_id=user_id,
                )
            )
            async for chunk in stream:
                delta = getattr(chunk, "delta", None)
                content_delta = getattr(delta, "content", None) or ""
                reasoning_delta = getattr(delta, "reasoning_content", None) or ""
                tool_call_deltas = getattr(delta, "tool_calls", None) or []
                if content_delta:
                    accumulated_content += content_delta
                    yield content_delta
                if reasoning_delta:
                    accumulated_reasoning += reasoning_delta
                    yield {"reasoning": reasoning_delta}
                for tool_call in tool_call_deltas:
                    accumulated_tool_calls.append(tool_call)
                    yield {
                        "tool_call": tool_call.model_dump(
                            exclude_none=True,
                            exclude=_PROVIDER_TOOL_CALL_METADATA,
                        )
                    }
                chunk_provider_parts = getattr(chunk, "provider_parts", None)
                if chunk_provider_parts is not None:
                    accumulated_provider_parts = [
                        dict(part) for part in chunk_provider_parts
                    ]
                chunk_usage = getattr(chunk, "usage", None)
                if chunk_usage:
                    final_usage = chunk_usage
            if final_usage:
                yield {"usage": final_usage.model_dump()}
            if accumulated_tool_calls:
                normalized_calls = [
                    tc.model_dump(
                        exclude_none=True, exclude=_PROVIDER_TOOL_CALL_METADATA
                    )
                    for tc in accumulated_tool_calls
                ]
                dialogue.append(
                    {
                        "role": "assistant",
                        "content": accumulated_content,
                        "reasoning_content": accumulated_reasoning or None,
                        "tool_calls": normalized_calls,
                        "iteration": current_turn,
                    }
                )
                messages.append(
                    Message(
                        role=MessageRole.ASSISTANT,
                        content=accumulated_content,
                        reasoning_content=accumulated_reasoning or None,
                        tool_calls=accumulated_tool_calls,
                        provider_parts=accumulated_provider_parts,
                    )
                )
                for tool_call in accumulated_tool_calls:
                    tool_kwargs: dict[str, Any] = {
                        "agent": agent,
                        "tool_call": tool_call,
                    }
                    if conversation_id is not None:
                        tool_kwargs["conversation_id"] = conversation_id
                    if workflow_run_id is not None:
                        tool_kwargs["workflow_run_id"] = workflow_run_id
                    if user_id is not None:
                        tool_kwargs["user_id"] = user_id
                    tool_result = await self._execute_tool(
                        **tool_kwargs, tool_discovery=discovery
                    )
                    display_result, model_result = get_tool_execution_payloads(
                        tool_result, tool_call.function.name
                    )
                    artifacts.extend(self._extract_artifacts(tool_result))
                    dialogue.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "tool_name": tool_call.function.name,
                            "content": display_result,
                            "iteration": current_turn,
                        }
                    )
                    messages.append(
                        Message(
                            role=MessageRole.TOOL,
                            content=model_result,
                            tool_call_id=tool_call.id,
                        )
                    )
                    yield {
                        "tool_result": {
                            "tool_call_id": tool_call.id,
                            "tool_name": tool_call.function.name,
                            "result": tool_result,
                        }
                    }
                continue
            dialogue.append(
                {
                    "role": "assistant",
                    "content": accumulated_content,
                    "reasoning_content": accumulated_reasoning or None,
                    "iteration": current_turn,
                }
            )
            yield {"dialogue": dialogue, "artifacts": artifacts}
            break

        else:
            yield {"dialogue": dialogue, "artifacts": artifacts}

    async def _build_messages(
        self,
        agent: Agent,
        message: str,
        context: dict[str, Any] | None = None,
        conversation_history: list[dict] | None = None,
        user_locale: str | None = None,
        images: list[Any] | None = None,
        files: list[Any] | None = None,
        user_id: str | None = None,
        conversation_id: Any = None,
        workflow_run_id: Any = None,
    ) -> list[Message]:
        """Build system, history, and current multimodal user messages."""
        messages: list[Message] = []
        base_prompt = agent.system_prompt or ""
        if context:
            base_prompt += "\n\nContext:\n" + "\n".join(
                f"- {k}: {v}" for k, v in context.items()
            )
        system_prompt = build_system_prompt(
            agent,
            base_prompt=base_prompt,
            user_locale=user_locale,
            invocation_mode=WORKFLOW_MODE,
        )
        if system_prompt:
            messages.append(Message(role=MessageRole.SYSTEM, content=system_prompt))
        for msg in conversation_history or []:
            role = msg.get("role", "user")
            if role in {"user", "assistant", "system"}:
                messages.append(
                    Message(role=MessageRole(role), content=msg.get("content", ""))
                )
        image_parts = []
        for item in images or []:
            url = item.get("url") if isinstance(item, dict) else item
            if url:
                image_parts.append(
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(
                            url=str(url),
                            asset_ref=item.get("asset_ref")
                            if isinstance(item, dict)
                            else None,
                        ),
                    )
                )
        if (
            image_parts
            and getattr(agent, "enable_attachments", False)
            and (conversation_id is not None or workflow_run_id is not None)
        ):
            from uuid import UUID

            from app.models.asset import AssetScopeType
            from app.models.user import User
            from app.services.asset_view import resolve_view_content

            model_id = await self._resolve_model_id(agent)
            if agent.team_id:
                model_config, _team_model = await model_manager.resolve_team_chat_model(
                    str(agent.team_id), model_id=model_id
                )
            else:
                model_config = await model_manager._get_model_config(model_id)
            input_capabilities = get_effective_input_capabilities(model_config)
            user = await User.get_or_none(id=user_id) if user_id else None
            scope_type = (
                AssetScopeType.CONVERSATION
                if conversation_id is not None
                else AssetScopeType.WORKFLOW_RUN
            )
            scope_id = UUID(
                str(conversation_id if conversation_id is not None else workflow_run_id)
            )
            for index, image_part in enumerate(image_parts):
                _asset, part, _marker = await resolve_view_content(
                    image_part.image.asset_ref,
                    scope_type=scope_type,
                    scope_id=scope_id,
                    user=user,
                    model_config=model_config,
                    agent=agent,
                    input_capabilities=input_capabilities,
                )
                image_parts[index] = part
        documents = self._describe_workflow_files(agent, files)
        if image_parts or documents:
            parts = [ContentPart(type=ContentType.TEXT, text=message), *image_parts]
            if documents:
                parts.append(
                    ContentPart(
                        type=ContentType.TEXT,
                        text=json.dumps({"documents": documents}, ensure_ascii=False),
                    )
                )
            user_content: str | list[ContentPart] = parts
        else:
            user_content = message
        messages.append(Message(role=MessageRole.USER, content=user_content))
        if agent.rag_mode != RAGMode.OFF:
            rag_context = await self._retrieve_rag_context(agent, message)
            if rag_context:
                messages.insert(
                    -1,
                    Message(
                        role=MessageRole.SYSTEM,
                        content=f"Relevant context:\n{rag_context}",
                    ),
                )
        return messages

    @staticmethod
    def _describe_workflow_files(
        agent: Agent, files: list[Any] | None
    ) -> list[dict[str, Any]]:
        """Return attachment references, never inlined extracted text."""
        if not files or not agent.enable_attachments:
            return []
        from app.api.v1.endpoints.chat_helpers.asset_tools import (
            describe_attachment_references,
        )

        return describe_attachment_references(files)

    async def _bind_scoped_attachments(
        self,
        *,
        agent: Agent,
        images: list[Any] | None,
        files: list[Any] | None,
        user_id: str | None,
        conversation_id: Any = None,
        workflow_run_id: Any = None,
    ) -> tuple[list[Any] | None, list[Any] | None]:
        """Bind submitted attachment URLs/ids to refs in the execution scope."""
        if not getattr(agent, "enable_attachments", False):
            return images, files
        if not images and not files:
            return images, files
        from uuid import UUID

        from app.models.asset import AssetScopeType
        from app.models.user import User
        from app.schemas.response import BusinessError, ResponseCode
        from app.services.asset import asset_service
        from app.services.asset_access import (
            authorize_asset_for_scope,
            authorize_asset_scope,
            authorize_history_asset_import,
            resolve_authorized_asset_ref,
        )

        if conversation_id is not None:
            scope_type = AssetScopeType.CONVERSATION
            if user_id is None:
                raise BusinessError(
                    code=ResponseCode.PERMISSION_DENIED,
                    msg_key="access_denied",
                    status_code=403,
                )
            scope_id = UUID(str(conversation_id))
        elif workflow_run_id is not None:
            scope_type = AssetScopeType.WORKFLOW_RUN
            scope_id = UUID(str(workflow_run_id))
        else:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR, msg_key="validation_error"
            )

        user = await User.get_or_none(id=user_id) if user_id else None
        expected_team_id = UUID(str(agent.team_id)) if agent.team_id else None
        # Authorize the conversation/run before any download or storage write.
        team_id = await authorize_asset_scope(
            scope_type=scope_type,
            scope_id=scope_id,
            user=user,
            expected_team_id=expected_team_id,
        )

        def attachment_url(item: Any) -> str | None:
            if isinstance(item, dict):
                nested = item.get("image_url")
                return item.get("url") or (
                    nested.get("url") if isinstance(nested, dict) else None
                )
            if isinstance(item, str):
                return item
            return getattr(item, "url", None)

        async def resolve_asset(item: Any) -> tuple[Any, str | None]:
            if isinstance(item, dict):
                ref = item.get("asset_ref")
                asset_id = item.get("asset_id")
            elif isinstance(item, str):
                ref = None
                asset_id = None
            else:
                ref = getattr(item, "asset_ref", None)
                asset_id = getattr(item, "asset_id", None)
            if ref:
                return (
                    await resolve_authorized_asset_ref(
                        ref,
                        scope_type=scope_type,
                        scope_id=scope_id,
                        user=user,
                        expected_team_id=team_id,
                    ),
                    ref,
                )
            if asset_id:
                try:
                    asset_uuid = UUID(str(asset_id))
                except (TypeError, ValueError) as exc:
                    raise BusinessError(
                        code=ResponseCode.VALIDATION_ERROR,
                        msg_key="validation_error",
                    ) from exc
                asset = await authorize_asset_for_scope(
                    asset_uuid,
                    scope_type=scope_type,
                    scope_id=scope_id,
                    user=user,
                    expected_team_id=team_id,
                )
                await authorize_history_asset_import(
                    asset, scope_type=scope_type, scope_id=scope_id, user=user
                )
                return asset, None
            url = attachment_url(item)
            if not url:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR, msg_key="validation_error"
                )
            from app.services.asset_url_import import (
                InternalDocument,
                load_url_document,
                persist_scoped_document,
            )

            config = getattr(agent, "attachment_config", None) or {}
            max_bytes = min(
                max(int(config.get("max_file_size") or 10 * 1024 * 1024), 1),
                50 * 1024 * 1024,
            )
            document = await load_url_document(
                url,
                scope_type=scope_type,
                scope_id=scope_id,
                user=user,
                expected_team_id=team_id,
                max_bytes=max_bytes,
            )
            if isinstance(document, InternalDocument):
                return document.asset, document.ref
            scoped = await persist_scoped_document(
                document.content,
                filename=document.filename,
                content_type=document.content_type,
                scope_type=scope_type,
                scope_id=scope_id,
                user=user,
                expected_team_id=team_id,
                provenance={
                    "origin": "external_url",
                    "url": None if url.startswith("data:") else url,
                    "final_url": None
                    if document.final_url.startswith("data:")
                    else document.final_url,
                },
            )
            return scoped.asset, scoped.ref

        async def bind_items(items: list[Any] | None) -> list[Any] | None:
            from urllib.parse import quote

            if not items:
                return items
            bound: list[Any] = []
            for item in items:
                if item is None or item == "":
                    continue
                asset, existing_ref = await resolve_asset(item)
                if asset is None:
                    raise BusinessError(
                        code=ResponseCode.VALIDATION_ERROR,
                        msg_key="validation_error",
                    )
                if existing_ref is None:
                    existing_ref = (
                        await asset_service.get_or_create_ref(
                            scope_type=scope_type,
                            scope_id=scope_id,
                            asset=asset,
                        )
                    ).ref
                data = dict(item) if isinstance(item, dict) else {}
                data.update(
                    {
                        "asset_ref": existing_ref,
                        "asset_id": str(asset.id),
                        "url": f"/api/v1/upload/files/{quote(asset.storage_key, safe='/')}",
                    }
                )
                if not (asset.content_type or "").lower().startswith("image/"):
                    data.update(
                        {
                            "filename": asset.display_filename,
                            "mime_type": asset.content_type,
                            "size": asset.size,
                        }
                    )
                bound.append(data)
            return bound

        return await bind_items(images), await bind_items(files)

    @staticmethod
    async def _resolve_model_id(agent: Agent) -> str | None:
        """Resolve the Agent's TeamModel selection to its global model UUID."""
        configured_team_model_id = getattr(agent, "model_id", None)
        if not configured_team_model_id:
            return None
        from app.models.model import TeamModel

        team_model = await TeamModel.filter(
            id=configured_team_model_id,
            team_id=agent.team_id,
        ).first()
        if not team_model:
            raise BusinessError(msg_key="agent_model_unavailable")
        return str(team_model.model_id)

    @staticmethod
    def _extract_artifacts(value: Any) -> list[Any]:
        if not isinstance(value, dict):
            return []
        artifacts: list[Any] = []
        for key in ("artifacts", "files"):
            items = value.get(key)
            if isinstance(items, list):
                artifacts.extend(item for item in items if isinstance(item, dict))
        nested = value.get("display_result")
        if isinstance(nested, dict):
            artifacts.extend(AgentService._extract_artifacts(nested))
        return artifacts

    async def _build_tool_discovery(
        self,
        tools: list[ToolDefinition] | None,
        agent: Agent,
        user_id: str | None,
    ) -> Any:
        """Tier a large authorized catalog behind discover/load tools."""
        from app.services.tool_discovery import build_tool_discovery

        return await build_tool_discovery(
            tools,
            factory=ToolDefinition.model_validate,
            agent=agent,
            user_id=user_id,
        )

    async def _get_agent_tools(
        self, agent: Agent, user_id: str | None = None
    ) -> list[ToolDefinition]:
        """Get tools configured for the agent."""
        tools = []

        tools_config = agent.tools_config or []

        for tool_cfg in tools_config:
            tool_type = tool_cfg.get("type", "")

            if tool_type == "builtin":
                # Built-in tools like web_search, code_interpreter, etc.
                tool_name = tool_cfg.get("name", "")
                tool_def = self._get_builtin_tool(tool_name)
                if tool_def:
                    tools.append(tool_def)
            elif tool_type == "skill":
                from app.services.skill import SkillService

                skill_id = tool_cfg.get("skill_id")
                if skill_id:
                    try:
                        skill = await SkillService.get_skill_for_team(
                            skill_id,
                            agent.team_id,
                            enabled_only=True,
                        )
                        tools.append(SkillService.to_tool_definition(skill))
                    except Exception as e:
                        logger.warning("Failed to get skill tool %s: %s", skill_id, e)
            elif tool_type == "mcp":
                tool_id = tool_cfg.get("server_id") or tool_cfg.get("tool_id")
                if not tool_id:
                    continue
                try:
                    from app.services.agent_tool_execution import list_agent_mcp_tools
                    from app.models.tool import ToolShare

                    mcp_server = await Tool.filter(id=tool_id, is_enabled=True).first()
                    if not mcp_server or not mcp_server.mcp_config:
                        continue
                    # Enforce team boundary: must belong to agent's team or be shared with it
                    server_team_id = getattr(mcp_server, "team_id", None)
                    if agent.team_id and server_team_id != agent.team_id:
                        has_share = await ToolShare.filter(
                            tool_id=mcp_server.id,
                            shared_with_team_id=agent.team_id,
                        ).exists()
                        if not has_share:
                            continue
                    for mcp_tool in await list_agent_mcp_tools(
                        agent, mcp_server, tool_cfg, user_id
                    ):
                        tools.append(
                            ToolDefinition(
                                type="function",
                                function=FunctionDefinition(
                                    name=f"mcp_{mcp_server.name}_{mcp_tool.name}",
                                    description=mcp_tool.description
                                    or f"MCP tool: {mcp_tool.name}",
                                    parameters=mcp_tool.parameters
                                    or {
                                        "type": "object",
                                        "properties": {},
                                        "required": [],
                                    },
                                ),
                            )
                        )
                except BusinessError:
                    raise
                except Exception as e:
                    logger.warning(
                        "Failed to get MCP tools for agent from %s: %s", tool_id, e
                    )

        from app.api.v1.endpoints.chat_helpers.asset_tools import (
            asset_tool_names_for_agent,
            build_asset_tools,
            model_supports_multimodal_input,
        )

        supports_multimodal = True
        if getattr(agent, "enable_attachments", False):
            try:
                model_id = await self._resolve_model_id(agent)
                if agent.team_id:
                    (
                        model_config,
                        _team_model,
                    ) = await model_manager.resolve_team_chat_model(
                        str(agent.team_id), model_id=model_id
                    )
                else:
                    model_config = await model_manager._get_model_config(model_id)
                supports_multimodal = model_supports_multimodal_input(model_config)
            except Exception:
                supports_multimodal = True

        asset_tool_names = asset_tool_names_for_agent(
            agent, supports_multimodal=supports_multimodal
        )
        if asset_tool_names:
            tools.extend(
                ToolDefinition.model_validate(schema)
                for schema in build_asset_tools()
                if schema["function"]["name"] in asset_tool_names
            )

        if agent.enable_image_generation:
            media_tool = self._get_builtin_tool("generate_image")
            if media_tool:
                tools.append(media_tool)

        if agent.enable_video_generation:
            media_tool = self._get_builtin_tool("generate_video")
            if media_tool:
                tools.append(media_tool)

        # If agentic RAG, add search tool
        if agent.rag_mode == RAGMode.AGENTIC:
            tools.append(
                ToolDefinition(
                    type="function",
                    function=FunctionDefinition(
                        name="search_knowledge_base",
                        description="Search the agent's knowledge base for relevant information",
                        parameters={
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "Search query",
                                },
                            },
                            "required": ["query"],
                        },
                    ),
                )
            )

        return tools

    def _get_builtin_tool(self, name: str) -> ToolDefinition | None:
        """Get a built-in tool definition."""
        from app.llm.tools import tool_registry

        tool_defs = tool_registry.to_openai_tools([name])
        if not tool_defs:
            return None
        return ToolDefinition.model_validate(tool_defs[0])

    @staticmethod
    def _delegated_tool_identity(tool_call: ToolCall) -> Any:
        """Per-call identity for a delegated call inside a workflow Agent node.

        Callers such as the workflow Agent node install a node-scoped identity;
        composing the model tool-call id here keeps one stable execution per
        tool call instead of reusing a single node-level id for different tools.
        """
        from dataclasses import replace

        from app.services.tool_context import current_tool_identity

        runtime = current_tool_identity()
        if runtime is None or not runtime.tool_call_prefix:
            return None
        call_id = getattr(tool_call, "id", None)
        if not call_id:
            return None
        return replace(runtime, tool_call_id=f"{runtime.tool_call_prefix}:{call_id}")

    async def _execute_tool(
        self,
        agent: Agent,
        tool_call: ToolCall,
        conversation_id: Any = None,
        workflow_run_id: Any = None,
        user_id: str | None = None,
        *,
        tool_discovery: Any = None,
    ) -> Any:
        """Execute a tool call with the caller's trusted runtime identity."""
        from app.services.tool_context import tool_identity_scope

        identity = self._delegated_tool_identity(tool_call)
        if identity is None:
            return await self._dispatch_tool_call(
                agent,
                tool_call,
                conversation_id=conversation_id,
                workflow_run_id=workflow_run_id,
                user_id=user_id,
                tool_discovery=tool_discovery,
            )
        with tool_identity_scope(identity):
            return await self._dispatch_tool_call(
                agent,
                tool_call,
                conversation_id=conversation_id,
                workflow_run_id=workflow_run_id,
                user_id=user_id,
                tool_discovery=tool_discovery,
            )

    async def _dispatch_tool_call(
        self,
        agent: Agent,
        tool_call: ToolCall,
        conversation_id: Any = None,
        workflow_run_id: Any = None,
        user_id: str | None = None,
        *,
        tool_discovery: Any = None,
    ) -> Any:
        """Execute a tool call and return the result."""
        import json

        tool_name = tool_call.function.name

        # Parse arguments
        try:
            if isinstance(tool_call.function.arguments, str):
                arguments = json.loads(tool_call.function.arguments)
            else:
                arguments = tool_call.function.arguments or {}
        except json.JSONDecodeError:
            logger.error(
                f"Failed to parse tool arguments: {tool_call.function.arguments}"
            )
            return {"error": t("invalid_tool_arguments")}

        # Discovery tools are read-only catalog operations over the schemas
        # this Agent already received; they never reach the execution boundary.
        if tool_discovery is not None:
            if tool_discovery.handles(tool_name):
                return await tool_discovery.execute(tool_name, arguments)
            if not tool_discovery.is_visible(tool_name):
                return tool_discovery.undiscovered_error(tool_name)
            tool_discovery.touch(tool_name)

        from app.api.v1.endpoints.chat_helpers.asset_tools import ASSET_TOOL_NAMES

        if tool_name in ASSET_TOOL_NAMES:
            from app.api.v1.endpoints.chat_tools import execute_tool_call
            from app.models.user import User

            user = await User.get_or_none(id=user_id) if user_id else None
            asset_kwargs: dict[str, Any] = {
                "agent": agent,
                "conversation_id": conversation_id,
                "workflow_run_id": workflow_run_id,
            }
            if user is not None:
                asset_kwargs["user"] = user
            return await execute_tool_call(tool_name, arguments, **asset_kwargs)

        if tool_name.startswith(("mcp_", "custom_")):
            from app.models.user import User
            from app.services.agent_tool_execution import execute_agent_stored_tool

            user = await User.get_or_none(id=user_id) if user_id else None
            return await execute_agent_stored_tool(agent, tool_name, arguments, user)

        if tool_name.startswith("skill_"):
            from app.api.v1.endpoints.chat_tools import execute_tool_call
            from app.models.user import User

            user = await User.get_or_none(id=user_id) if user_id else None
            return await execute_tool_call(
                tool_name,
                arguments,
                agent=agent,
                user=user,
                conversation_id=conversation_id,
                workflow_run_id=workflow_run_id,
            )

        # Builtins execute as stable team definitions through the unified
        # connection/approval boundary; there is no ToolConfig fallback here.
        agent_tool_config: dict[str, Any] = {}
        binding: dict[str, Any] = {
            "connection_mode": None,
            "connection_id": None,
        }
        if getattr(agent, "tools_config", None):
            for tc in agent.tools_config:
                if (
                    isinstance(tc, dict)
                    and tc.get("type") == "builtin"
                    and tc.get("name") == tool_name
                ):
                    agent_tool_config = tc.get("config") or {}
                    from app.services.builtin_tools import (
                        extract_builtin_binding,
                    )

                    binding = extract_builtin_binding(tc)
                    break

        from app.models.tool_approval import ExecutionEntrypoint
        from app.models.user import User
        from app.services.tool import ToolExecutor
        from app.services.tool_context import (
            coerce_execution_entrypoint,
            current_tool_identity,
            get_agent_tool_require_approval,
        )
        from app.services.tool_execution import PendingToolApproval, ToolCallContext

        user = await User.get_or_none(id=user_id) if user_id else None
        if user is None or agent.team_id is None:
            return {
                "error": t("user_context_required"),
                "tool_name": tool_name,
                "success": False,
            }

        runtime = current_tool_identity()
        from app.services.builtin_tools import parse_optional_uuid

        try:
            bound_connection_id = parse_optional_uuid(binding["connection_id"])
        except BusinessError as exc:
            return {
                "error": t(exc.msg_key or "tool_connection_invalid", **exc.kwargs),
                "tool_name": tool_name,
                "success": False,
            }
        context = ToolCallContext(
            actor=user,
            team_id=agent.team_id,
            entrypoint=(
                coerce_execution_entrypoint(runtime.entrypoint)
                if runtime
                else ExecutionEntrypoint.AGENT_RUN
            ),
            entrypoint_id=(
                runtime.entrypoint_id
                if runtime and runtime.entrypoint_id
                else str(agent.id)
            ),
            run_kind=(
                _coerce_run_kind(runtime.run_kind)
                if runtime and runtime.run_id
                else None
            ),
            run_id=runtime.run_id if runtime else None,
            tool_call_id=runtime.tool_call_id if runtime else None,
            connection_mode=binding["connection_mode"],
            connection_id=bound_connection_id,
            interactive=runtime.interactive if runtime else False,
            require_approval=get_agent_tool_require_approval(agent, tool_name),
        )

        try:
            result = await ToolExecutor().execute_builtin_tool(
                tool_name=tool_name,
                arguments=arguments,
                team_id=agent.team_id,
                context=context,
                conversation_id=conversation_id,
                workflow_run_id=workflow_run_id,
                agent_tool_config=agent_tool_config,
                agent=agent,
                user=user,
            )
        except BusinessError as exc:
            return {
                "error": t(exc.msg_key or "tool_execution_failed", **exc.kwargs),
                "tool_name": tool_name,
                "success": False,
            }
        except Exception as e:
            logger.exception(f"Tool execution error: {e}")
            return {
                "error": tool_error_message(e),
                "success": False,
            }

        if isinstance(result, PendingToolApproval):
            # AgentService.chat/chat_stream have no durable pause: returning an
            # interaction object here would be stringified into a fake tool
            # result (silent success). Fail closed with an explicit error and
            # drop the unexecuted request so nothing can be approved later.
            from app.schemas.tool_approval import ToolExecutionCancelReason
            from app.services import tool_approvals

            try:
                await tool_approvals.cancel_execution(
                    result.execution_id,
                    reason=ToolExecutionCancelReason.CANCELLED,
                )
            except Exception:
                logger.warning(
                    "Failed to cancel un-resumable tool approval %s",
                    result.execution_id,
                    exc_info=True,
                )
            return {
                "error": t("tool_approval_unavailable"),
                "tool_name": tool_name,
                "success": False,
            }
        return result

    async def _retrieve_rag_context(
        self,
        agent: Agent,
        query: str,
    ) -> str | None:
        """Retrieve relevant context from knowledge bases."""
        try:
            # Load agent's knowledge bases
            agent_kbs = await AgentKnowledgeBase.filter(
                agent_id=agent.id
            ).prefetch_related("knowledge_base")

            if not agent_kbs:
                return None

            from app.services.retrieval import (
                RetrievalRequest,
                RetrievalTarget,
                retrieve,
                validated_search_mode,
            )

            targets = tuple(
                RetrievalTarget(
                    kb_id=link.knowledge_base.id,
                    kb_name=link.knowledge_base.name,
                    team_id=link.knowledge_base.team_id,
                    status=link.knowledge_base.status,
                    embedding_model_id=link.knowledge_base.embedding_model_id,
                    rerank_model_id=link.knowledge_base.rerank_model_id,
                    settings=link.knowledge_base.settings,
                    search_mode=validated_search_mode(link.search_mode),
                    top_k=link.retrieval_top_k,
                    score_threshold=link.score_threshold,
                )
                for link in agent_kbs
                if link.knowledge_base
            )
            response = await retrieve(
                RetrievalRequest(query=query, targets=targets, top_k=10)
            )
            if not response.results:
                return None

            context_parts = []
            for chunk in response.results:
                context_parts.append(f"[{chunk['kb_name']}] {chunk.get('content', '')}")

            return "\n\n".join(context_parts)

        except Exception as e:
            logger.warning(f"RAG retrieval failed: {e}")
            return None
