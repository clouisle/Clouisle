from __future__ import annotations

import json
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.audit_log import AuditLog
from app.models.model import Model
from app.models.site_setting import SiteSetting
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, TeamMember, User
from app.schemas.tool_approval import (
    ApprovalRequestStatus,
    ApprovalVote,
    ToolExecutionStatus,
)
from app.services import tool_approvals
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_platform_tools import (
    build_colsland_bot_platform_tools,
    execute_colsland_bot_platform_tool,
    get_colsland_bot_clearable_platform_tools,
    get_colsland_bot_platform_tool_group,
    is_colsland_bot_platform_tool,
)
from app.services.tool_context import RuntimeToolIdentity, tool_identity_scope


async def _init_db() -> None:
    await Tortoise.init(
        db_url="sqlite://:memory:",
        modules={"models": ["app.models"]},
    )
    await Tortoise.generate_schemas()


async def _create_user(
    username: str,
    *,
    is_superuser: bool = False,
    permissions: tuple[str, ...] = (),
) -> User:
    user = await User.create(
        id=uuid4(),
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=is_superuser,
        locale="en",
    )
    if permissions:
        role = await Role.create(
            id=uuid4(),
            name=f"role_{username}_{uuid4().hex[:6]}",
            description="test role",
        )
        for code in permissions:
            perm, _ = await Permission.get_or_create(
                code=code,
                defaults={
                    "id": uuid4(),
                    "scope": code.split(":", 1)[0],
                    "description": code,
                },
            )
            await role.permissions.add(perm)
        await user.roles.add(role)
    return user


async def _approve_and_resume(
    tool_name: str,
    args: dict,
    *,
    agent,
    user,
    call_id: str,
) -> dict:
    identity = RuntimeToolIdentity(
        run_kind="agent",
        run_id=uuid4(),
        tool_call_id=call_id,
        entrypoint="agent_chat",
        interactive=True,
    )
    with tool_identity_scope(identity):
        paused = await execute_colsland_bot_platform_tool(
            tool_name, args, agent=agent, user=user
        )
    assert isinstance(paused, ToolInteractionRequest)
    execution_id = paused.arguments["execution_id"]
    req_row = await ToolApprovalRequest.filter(
        execution_id=execution_id,
        status=ApprovalRequestStatus.PENDING,
    ).first()
    assert req_row is not None
    await tool_approvals.decide_approval(
        req_row.id,
        user,
        decision=ApprovalVote.APPROVE,
        reason="ok",
        idempotency_key=f"approve-{call_id}",
    )
    with tool_identity_scope(identity):
        resumed = json.loads(
            await execute_colsland_bot_platform_tool(
                tool_name, {}, agent=agent, user=user
            )
        )
    execution = await ToolExecution.get(id=execution_id)
    assert execution.status == ToolExecutionStatus.SUCCEEDED
    return resumed


@pytest.mark.anyio
async def test_admin_readonly_tools_and_rbac_isolation():
    await _init_db()
    try:
        admin = await _create_user("admin", is_superuser=True)
        plain = await _create_user("plain", permissions=("project:read",))
        _, admin_bot = await ensure_colsland_bot(admin)
        _, plain_bot = await ensure_colsland_bot(plain)

        # Plain user sees zero admin tools.
        plain_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(plain_bot, plain.id)
        }
        assert not any(name.startswith("admin_") for name in plain_names)
        assert is_colsland_bot_platform_tool("admin_get_dashboard_summary") is True
        assert (
            get_colsland_bot_platform_tool_group("admin_get_dashboard_summary")
            == "Admin"
        )
        clearable = get_colsland_bot_clearable_platform_tools()
        assert "admin_get_dashboard_summary" in clearable
        assert "admin_query_audit_logs" in clearable

        team = await Team.create(id=uuid4(), name="Ops", description="", owner=admin)
        await AuditLog.create(
            id=uuid4(),
            user_id=admin.id,
            username="admin",
            action="login_success",
            resource_type="user",
            resource_id=str(admin.id),
            resource_name="admin",
            operation="login",
            status="success",
        )
        await Model.create(
            id=uuid4(),
            name="M1",
            provider="openai",
            model_id="gpt-4o",
            model_type="chat",
            api_key="enc-secret",
            is_enabled=True,
        )
        await SiteSetting.create(
            id=uuid4(),
            key="site_name",
            value="Clouisle",
            value_type="string",
            category="general",
        )
        await SiteSetting.create(
            id=uuid4(),
            key="object_storage_secret_key",
            value="top-secret",
            value_type="string",
            category="storage",
        )
        await SiteSetting.create(
            id=uuid4(),
            key="object_storage_access_key",
            value="",
            value_type="string",
            category="storage",
        )
        await SiteSetting.create(
            id=uuid4(),
            key="smtp_password",
            value="mail-secret",
            value_type="string",
            category="email",
        )

        # Dashboard summary.
        summary = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_get_dashboard_summary", {}, agent=admin_bot, user=admin
            )
        )
        assert summary["users_total"] == 2
        assert summary["teams_total"] == 1
        assert summary["models_enabled"] == 1
        assert team is not None

        # Audit logs query with filters.
        logs = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_query_audit_logs",
                {
                    "action": "login_success",
                    "resource_type": "user",
                    "resource_id": str(admin.id),
                    "username": "adm",
                    "status": "success",
                    "limit": 10,
                },
                agent=admin_bot,
                user=admin,
            )
        )
        assert logs["total"] == 1
        assert logs["has_more"] is False
        assert logs["filters_applied"]["action"] == "login_success"

        # Unfiltered queries cover optional branch paths.
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_query_audit_logs", {}, agent=admin_bot, user=admin
                )
            )["total"]
            == 1
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_list_users", {}, agent=admin_bot, user=admin
                )
            )["total"]
            == 2
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_list_roles", {}, agent=admin_bot, user=admin
                )
            )["total"]
            >= 1
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_list_models", {}, agent=admin_bot, user=admin
                )
            )["total"]
            == 1
        )
        assert (
            json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_get_site_settings", {"keys": []}, agent=admin_bot, user=admin
                )
            )["matched"]
            >= 1
        )

        # List users with search & is_active.
        users = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_users",
                {"search": "plain", "is_active": True, "limit": True},
                agent=admin_bot,
                user=admin,
            )
        )
        assert users["total"] == 1
        assert users["items"][0]["username"] == "plain"
        assert users["offset"] == 0
        assert users["next_offset"] is None

        # Multi-page offset pagination returns disjoint items and exact next_offset.
        page1 = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_users",
                {"limit": 1, "offset": 0},
                agent=admin_bot,
                user=admin,
            )
        )
        assert page1["total"] >= 2
        assert page1["has_more"] is True
        assert page1["next_offset"] == 1
        page2 = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_users",
                {"limit": 1, "offset": page1["next_offset"]},
                agent=admin_bot,
                user=admin,
            )
        )
        assert len(page2["items"]) == 1
        assert page2["items"][0]["id"] != page1["items"][0]["id"]

        # List roles.
        roles = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_roles",
                {"search": "role_plain"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert roles["total"] == 1
        assert "project:read" in roles["items"][0]["permissions"]
        compact_roles = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_roles",
                {"search": "role_plain", "include_permissions": False},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "permissions" not in compact_roles["items"][0]
        assert compact_roles["items"][0]["permission_count"] >= 1

        # List models (never leaks api_key).
        models = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_list_models",
                {"model_type": "chat", "enabled_only": True, "limit": "bad"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert models["total"] == 1
        assert models["items"][0]["has_api_key"] is True
        assert "enc-secret" not in json.dumps(models)

        # Site settings masks sensitive keys & excludes integration keys.
        settings = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_get_site_settings",
                {"keys": ["site_name", "object_storage_secret_key", "smtp_password"]},
                agent=admin_bot,
                user=admin,
            )
        )
        assert settings["settings"]["site_name"] == "Clouisle"
        assert settings["settings"]["object_storage_secret_key"] == "***"
        assert settings["masked_keys"] == ["object_storage_secret_key"]
        assert "smtp_password" not in settings["settings"]

        cat_settings = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_get_site_settings",
                {"category": "storage"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert cat_settings["settings"]["object_storage_access_key"] is None
        assert cat_settings["settings"]["object_storage_secret_key"] == "***"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_admin_write_tools_with_approvals_and_guards():
    await _init_db()
    try:
        admin = await _create_user("admin", is_superuser=True)
        user = await _create_user("alice")
        _, admin_bot = await ensure_colsland_bot(admin)

        default_team = await Team.create(
            id=uuid4(), name="Default", description="", owner=admin, is_default=True
        )
        model = await Model.create(
            id=uuid4(),
            name="M1",
            provider="openai",
            model_id="gpt-4o",
            model_type="chat",
            is_enabled=True,
        )
        await SiteSetting.create(
            id=uuid4(),
            key="site_name",
            value="OldName",
            value_type="string",
            category="general",
        )
        await SiteSetting.create(
            id=uuid4(),
            key="object_storage_secret_key",
            value="old-secret",
            value_type="string",
            category="storage",
        )

        # User status guards.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user_status",
                {"user_id": "bad", "status": "inactive"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user_status",
                {"user_id": str(user.id), "status": "banned"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user_status",
                {"user_id": str(uuid4()), "status": "inactive"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user_status",
                {"user_id": str(admin.id), "status": "inactive"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user_status",
                {"user_id": str(user.id), "status": "active"},
                agent=admin_bot,
                user=admin,
            )
        )

        # Deactivate & re-activate alice via approval.
        deactivated = await _approve_and_resume(
            "admin_update_user_status",
            {"user_id": str(user.id), "status": "inactive"},
            agent=admin_bot,
            user=admin,
            call_id="deact-1",
        )
        assert deactivated["is_active"] is False

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user_status",
                {"user_id": str(user.id), "status": "inactive"},
                agent=admin_bot,
                user=admin,
            )
        )

        reactivated = await _approve_and_resume(
            "admin_update_user_status",
            {"user_id": str(user.id), "status": "active"},
            agent=admin_bot,
            user=admin,
            call_id="react-1",
        )
        assert reactivated["is_active"] is True

        # Create & delete team via approval + guards.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_team", {"name": "   "}, agent=admin_bot, user=admin
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_team", {"name": "Default"}, agent=admin_bot, user=admin
            )
        )
        created_team = await _approve_and_resume(
            "admin_create_team",
            {"name": "New Admin Team", "description": "ops"},
            agent=admin_bot,
            user=admin,
            call_id="create-team-1",
        )
        assert created_team["success"] is True

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_team",
                {"team_id": str(default_team.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_team",
                {"team_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        deleted_team = await _approve_and_resume(
            "admin_delete_team",
            {"team_id": created_team["id"]},
            agent=admin_bot,
            user=admin,
            call_id="del-team-1",
        )
        assert deleted_team["success"] is True
        assert await Team.get_or_none(id=created_team["id"]) is None

        # Toggle model via approval + guards.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_toggle_model",
                {"model_id": str(model.id), "is_enabled": "yes"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_toggle_model",
                {"model_id": str(uuid4()), "is_enabled": False},
                agent=admin_bot,
                user=admin,
            )
        )
        toggled = await _approve_and_resume(
            "admin_toggle_model",
            {"model_id": str(model.id), "is_enabled": False},
            agent=admin_bot,
            user=admin,
            call_id="toggle-model-1",
        )
        assert toggled["is_enabled"] is False

        # Update site settings via approval + guards.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_site_settings",
                {"settings": {}},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_site_settings",
                {"settings": {"missing_key": "x"}},
                agent=admin_bot,
                user=admin,
            )
        )
        updated_settings = await _approve_and_resume(
            "admin_update_site_settings",
            {
                "settings": {
                    "site_name": "NewName",
                    "object_storage_secret_key": "new-secret",
                }
            },
            agent=admin_bot,
            user=admin,
            call_id="upd-settings-1",
        )
        assert updated_settings["values"]["site_name"] == "NewName"
        assert updated_settings["values"]["object_storage_secret_key"] == "***"
        assert "new-secret" not in json.dumps(updated_settings)

        # Finding 4: storage validation rejects switching to s3 without required fields,
        # and SiteSetting.set_value is used for persistence.
        await SiteSetting.create(
            id=uuid4(),
            key="upload_storage_backend",
            value="local",
            value_type="string",
            category="storage",
        )
        await SiteSetting.create(
            id=uuid4(),
            key="default_language",
            value="en",
            value_type="string",
            category="general",
        )
        bad_storage = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_site_settings",
                {"settings": {"upload_storage_backend": "s3"}},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in bad_storage
        from unittest.mock import AsyncMock, patch

        with patch.object(SiteSetting, "set_value", new=AsyncMock()) as mock_set_value:
            lang_res = await _approve_and_resume(
                "admin_update_site_settings",
                {"settings": {"default_language": "zh"}},
                agent=admin_bot,
                user=admin,
                call_id="upd-settings-lang",
            )
            assert lang_res["success"] is True
            mock_set_value.assert_awaited_once()
            assert mock_set_value.call_args.kwargs["key"] == "default_language"
            assert mock_set_value.call_args.kwargs["value"] == "zh"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_admin_query_audit_logs_rejects_invalid_resource_id():
    await _init_db()
    try:
        admin = await _create_user("audit_admin", is_superuser=True)
        _, admin_bot = await ensure_colsland_bot(admin)
        result = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_query_audit_logs",
                {"resource_id": "not-a-uuid"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in result
        assert result["field"] == "resource_id"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_admin_delete_team_anchor_selection():
    await _init_db()
    try:
        owner = await _create_user(
            "anchor_admin", permissions=("admin:team:delete",)
        )
        _, owner_bot = await ensure_colsland_bot(owner)
        # Deliberately create the actor's team AFTER an unrelated oldest team.
        oldest = await Team.create(id=uuid4(), name="Oldest", description="")
        member_team = await Team.create(id=uuid4(), name="Actor Team", description="")
        target = await Team.create(id=uuid4(), name="Target", description="")
        await TeamMember.create(id=uuid4(), team=member_team, user=owner, role="owner")

        identity = RuntimeToolIdentity(
            run_kind="agent",
            run_id=uuid4(),
            tool_call_id="del-anchor-1",
            entrypoint="agent_chat",
            interactive=True,
        )
        with tool_identity_scope(identity):
            paused = await execute_colsland_bot_platform_tool(
                "admin_delete_team",
                {"team_id": str(target.id)},
                agent=owner_bot,
                user=owner,
            )
        assert isinstance(paused, ToolInteractionRequest)
        execution_id = paused.arguments["execution_id"]
        execution = await ToolExecution.get(id=execution_id)
        assert execution.team_id == member_team.id
        assert execution.team_id != oldest.id
        assert execution.team_id != target.id
        req_row = await ToolApprovalRequest.filter(
            execution_id=execution_id, status=ApprovalRequestStatus.PENDING
        ).first()
        assert req_row is not None
        assert req_row.masked_display["parameters"]["action"] == "delete_team"
        await tool_approvals.decide_approval(
            req_row.id,
            owner,
            decision=ApprovalVote.APPROVE,
            reason="ok",
            idempotency_key="approve-del-anchor-1",
        )
        with tool_identity_scope(identity):
            resumed = json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_delete_team", {}, agent=owner_bot, user=owner
                )
            )
        assert resumed["success"] is True
        assert await Team.get_or_none(id=target.id) is None
        # Surviving anchor execution completes normally (no cascade deletion).
        finished = await ToolExecution.get(id=execution_id)
        assert finished.status == ToolExecutionStatus.SUCCEEDED

        # No surviving anchor for the actor -> fail before creating any execution.
        superadmin = await _create_user("anchor_super", is_superuser=True)
        _, super_bot = await ensure_colsland_bot(superadmin)
        only_target = await Team.create(id=uuid4(), name="Lonely", description="")
        # Remove other teams so no surviving team exists.
        await Team.filter(id__in=[oldest.id, member_team.id]).delete()
        before_count = await ToolExecution.all().count()
        denied = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_team",
                {"team_id": str(only_target.id)},
                agent=super_bot,
                user=superadmin,
            )
        )
        assert "error" in denied
        assert await ToolExecution.all().count() == before_count
        assert await Team.get_or_none(id=only_target.id) is not None
    finally:
        await Tortoise.close_connections()
