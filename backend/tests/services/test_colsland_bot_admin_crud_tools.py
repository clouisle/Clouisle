from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm.tools.interaction import ToolInteractionRequest
from app.models.audit_log import AuditLog
from app.models.model import Model, TeamModel
from app.models.tool_approval import ToolApprovalRequest, ToolExecution
from app.models.user import Permission, Role, Team, User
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
    tool_name: str, args: dict, *, agent, user, call_id: str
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
        execution_id=execution_id, status=ApprovalRequestStatus.PENDING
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
async def test_admin_models_and_team_models_crud_with_secret_masking():
    await _init_db()
    try:
        admin = await _create_user("admin", is_superuser=True)
        plain = await _create_user("plain")
        _, admin_bot = await ensure_colsland_bot(admin)
        _, plain_bot = await ensure_colsland_bot(plain)
        team = await Team.create(id=uuid4(), name="MTeam", description="", owner=admin)

        assert is_colsland_bot_platform_tool("admin_create_model") is True
        assert get_colsland_bot_platform_tool_group("admin_create_model") == "Admin"
        assert "admin_test_model" in get_colsland_bot_clearable_platform_tools()
        plain_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(plain_bot, plain.id)
        }
        assert "admin_create_model" not in plain_names
        admin_names = {
            s["function"]["name"]
            for s in await build_colsland_bot_platform_tools(admin_bot, admin.id)
        }
        assert "admin_create_model" in admin_names
        assert "admin_add_team_model" in admin_names

        secret_key = "sk-super-secret-value-999"
        with patch(
            "app.services.colsland_bot_admin_crud_tools.admin_models_api._ensure_model_endpoint_allowed",
            new=AsyncMock(return_value="https://api.openai.com/v1"),
        ):
            created = await _approve_and_resume(
                "admin_create_model",
                {
                    "name": "GPT QA",
                    "provider": "openai",
                    "model_id": "gpt-4o-mini",
                    "model_type": "chat",
                    "provider_display_name": " OpenAI ",
                    "api_key": secret_key,
                    "is_default": True,
                },
                agent=admin_bot,
                user=admin,
                call_id="c-model-1",
            )
            assert created["success"] is True
            assert created["has_api_key"] is True
            assert secret_key not in json.dumps(created)
            model_id = created["id"]

            # Audit log never contains raw api_key.
            audit = await AuditLog.filter(
                action="create_model", resource_id=model_id
            ).first()
            assert audit is not None
            assert secret_key not in json.dumps(audit.changes or {})

            # Update model (including clearing api_key with "").
            updated = await _approve_and_resume(
                "admin_update_model",
                {
                    "model_id": model_id,
                    "name": "GPT QA v2",
                    "provider_display_name": "   ",
                    "api_key": "",
                    "is_default": True,
                },
                agent=admin_bot,
                user=admin,
                call_id="u-model-1",
            )
            assert updated["name"] == "GPT QA v2"
            assert updated["has_api_key"] is False
            update_audit = await AuditLog.get(
                action="update_model", resource_id=model_id
            )
            assert update_audit.changes["before"]["has_api_key"] is True
            assert update_audit.changes["after"]["has_api_key"] is False
            assert secret_key not in json.dumps(update_audit.changes)

            def provider_settings(credential):
                return {"timeout": 30, "headers": {"X-Provider-Credential": credential}}

            async def update_settings(call_id, **settings):
                await _approve_and_resume(
                    "admin_update_model",
                    {"model_id": model_id, **settings},
                    agent=admin_bot,
                    user=admin,
                    call_id=call_id,
                )
                return (
                    await AuditLog.filter(action="update_model", resource_id=model_id)
                    .order_by("-created_at")
                    .first()
                )

            changes = (
                await update_settings(
                    "u-model-settings",
                    config=provider_settings("credential-before"),
                    default_params={"temperature": 0.2, "max_tokens": 512},
                    capabilities={"input_modalities": ["text"]},
                )
            ).changes
            assert set(changes["after"]) == {"config", "default_params", "capabilities"}
            assert changes["after"]["config"] == {"timeout": 30, "headers": "***"}
            assert changes["after"]["default_params"] == {
                "temperature": 0.2,
                "max_tokens": 512,
            }
            assert changes["after"]["capabilities"]["input_modalities"] == ["text"]

            rotated = (
                await update_settings(
                    "u-model-settings-rotated",
                    config=provider_settings("credential-after"),
                )
            ).changes
            assert rotated == {
                "before": {"config": "[redacted]"},
                "after": {"config": "[redacted value changed]"},
            }
            assert "credential-" not in json.dumps([changes, rotated])

            # Set default + test model.
            default_res = await _approve_and_resume(
                "admin_set_default_model",
                {"model_id": model_id},
                agent=admin_bot,
                user=admin,
                call_id="d-model-1",
            )
            assert default_res["is_default"] is True

        with patch(
            "app.services.colsland_bot_admin_crud_tools.admin_models_api.test_model_connection",
            new=AsyncMock(
                return_value=SimpleNamespace(data={"success": True, "latency_ms": 42})
            ),
        ):
            tested = json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_test_model",
                    {"model_id": model_id},
                    agent=admin_bot,
                    user=admin,
                )
            )
            assert tested["success"] is True

        # Missing model / bad uuid / invalid capabilities.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_model", {"model_id": "bad"}, agent=admin_bot, user=admin
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_model",
                {"model_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_model",
                {"model_id": model_id, "capabilities": "bad"},
                agent=admin_bot,
                user=admin,
            )
        )

        # Team model auth CRUD.
        added_tm = await _approve_and_resume(
            "admin_add_team_model",
            {
                "team_id": str(team.id),
                "model_id": model_id,
                "daily_token_limit": 1000,
                "priority": 5,
            },
            agent=admin_bot,
            user=admin,
            call_id="tm-add-1",
        )
        assert added_tm["daily_token_limit"] == 1000

        # Duplicate rejected.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_add_team_model",
                {"team_id": str(team.id), "model_id": model_id},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_add_team_model",
                {"team_id": str(uuid4()), "model_id": model_id},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_add_team_model",
                {"team_id": str(team.id), "model_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )

        upd_tm = await _approve_and_resume(
            "admin_update_team_model",
            {"team_id": str(team.id), "model_id": model_id, "daily_token_limit": 5000},
            agent=admin_bot,
            user=admin,
            call_id="tm-upd-1",
        )
        assert upd_tm["daily_token_limit"] == 5000

        rem_tm = await _approve_and_resume(
            "admin_remove_team_model",
            {"team_id": str(team.id), "model_id": model_id},
            agent=admin_bot,
            user=admin,
            call_id="tm-rem-1",
        )
        assert rem_tm["success"] is True
        assert not await TeamModel.filter(team_id=team.id, model_id=model_id).exists()
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_remove_team_model",
                {"team_id": str(team.id), "model_id": model_id},
                agent=admin_bot,
                user=admin,
            )
        )

        del_m = await _approve_and_resume(
            "admin_delete_model",
            {"model_id": model_id},
            agent=admin_bot,
            user=admin,
            call_id="d-model-2",
        )
        assert del_m["success"] is True
        assert await Model.get_or_none(id=model_id) is None

        # Additional model / team_model edge branches.
        with patch(
            "app.services.colsland_bot_admin_crud_tools.admin_models_api._ensure_model_endpoint_allowed",
            new=AsyncMock(return_value=None),
        ):
            m2 = await _approve_and_resume(
                "admin_create_model",
                {
                    "name": "Local Ollama",
                    "provider": "ollama",
                    "model_identifier": "llama3",
                    "model_type": "chat",
                },
                agent=admin_bot,
                user=admin,
                call_id="c-model-2",
            )
            upd_m2 = await _approve_and_resume(
                "admin_update_model",
                {"model_id": m2["id"], "capabilities": {"input_modalities": ["text"]}},
                agent=admin_bot,
                user=admin,
                call_id="u-model-2",
            )
            assert upd_m2["changed"] == ["capabilities"]
            noop_m2 = await _approve_and_resume(
                "admin_update_model",
                {"model_id": m2["id"]},
                agent=admin_bot,
                user=admin,
                call_id="u-model-noop",
            )
            assert noop_m2["changed"] == []
            tm2 = await _approve_and_resume(
                "admin_add_team_model",
                {"team_id": str(team.id), "model_id": m2["id"], "priority": True},
                agent=admin_bot,
                user=admin,
                call_id="tm-add-2",
            )
            assert tm2["priority"] == 1
            # Team-model previews include action and validated values.
            from app.services.colsland_bot_admin_crud_tools import (
                _prepare_remove_team_model_approval,
                _prepare_update_team_model_approval,
            )
            from app.services.colsland_bot_platform_tools import (
                BotPlatformToolContext,
            )

            ctx = BotPlatformToolContext(agent=admin_bot, user=admin)
            upd_plan = await _prepare_update_team_model_approval(
                {
                    "team_id": str(team.id),
                    "model_id": m2["id"],
                    "daily_token_limit": 321,
                },
                ctx,
            )
            assert upd_plan.preview["action"] == "update_team_model"
            assert upd_plan.preview["updates"] == {"daily_token_limit": 321}
            rem_plan = await _prepare_remove_team_model_approval(
                {"team_id": str(team.id), "model_id": m2["id"]}, ctx
            )
            assert rem_plan.preview["action"] == "remove_team_model"
            assert "updates" not in rem_plan.preview

            # Quota validation rejects negatives and invalid types.
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_add_team_model",
                    {
                        "team_id": str(team.id),
                        "model_id": m2["id"],
                        "daily_token_limit": -1,
                    },
                    agent=admin_bot,
                    user=admin,
                )
            )
            assert "error" in json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_update_team_model",
                    {
                        "team_id": str(team.id),
                        "model_id": m2["id"],
                        "monthly_request_limit": "many",
                    },
                    agent=admin_bot,
                    user=admin,
                )
            )
            # model_identifier wins over legacy model_id when both are sent.
            pref = await _approve_and_resume(
                "admin_create_model",
                {
                    "name": "Preferred Identifier",
                    "provider": "ollama",
                    "model_identifier": "preferred-id",
                    "model_id": "legacy-id",
                    "model_type": "chat",
                },
                agent=admin_bot,
                user=admin,
                call_id="c-model-pref",
            )
            assert pref["model_identifier"] == "preferred-id"
            assert pref["model_id"] != "legacy-id"
            noop_tm = await _approve_and_resume(
                "admin_update_team_model",
                {"team_id": str(team.id), "model_id": m2["id"]},
                agent=admin_bot,
                user=admin,
                call_id="tm-upd-noop",
            )
            assert noop_tm["changed"] == []
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_admin_users_and_roles_crud():
    await _init_db()
    try:
        admin = await _create_user("admin", is_superuser=True)
        _, admin_bot = await ensure_colsland_bot(admin)
        await Team.create(
            id=uuid4(), name="Default", description="", owner=admin, is_default=True
        )
        perm, _ = await Permission.get_or_create(
            code="project:read",
            defaults={"id": uuid4(), "scope": "project", "description": "read"},
        )
        perm2, _ = await Permission.get_or_create(
            code="kb:read",
            defaults={"id": uuid4(), "scope": "kb", "description": "read"},
        )
        sys_role = await Role.create(
            id=uuid4(), name="SysRole", description="sys", is_system_role=True
        )
        assert perm is not None and perm2 is not None

        # Role CRUD + guards.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_role", {"name": "  "}, agent=admin_bot, user=admin
            )
        )
        created_role = await _approve_and_resume(
            "admin_create_role",
            {"name": "QA Role", "description": "d", "permissions": ["project:read"]},
            agent=admin_bot,
            user=admin,
            call_id="c-role-1",
        )
        assert created_role["success"] is True
        role_id = created_role["id"]

        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_role", {"name": "QA Role"}, agent=admin_bot, user=admin
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_role",
                {"role_id": str(sys_role.id), "name": "H"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_role",
                {"role_id": str(sys_role.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_role",
                {"role_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )

        upd_role = await _approve_and_resume(
            "admin_update_role",
            {
                "role_id": role_id,
                "name": "QA Role v2",
                "description": "v2",
                "permissions": ["kb:read"],
            },
            agent=admin_bot,
            user=admin,
            call_id="u-role-1",
        )
        assert upd_role["name"] == "QA Role v2"
        assert upd_role["permissions"] == ["kb:read"]

        # User CRUD + guards.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_user",
                {"username": "", "email": ""},
                agent=admin_bot,
                user=admin,
            )
        )
        created_user = await _approve_and_resume(
            "admin_create_user",
            {
                "username": "newqa",
                "email": "newqa@example.com",
                "role_names": ["QA Role v2"],
            },
            agent=admin_bot,
            user=admin,
            call_id="c-user-1",
        )
        assert created_user["success"] is True
        assert created_user["force_password_change"] is True
        user_id = created_user["id"]

        # Duplicate user / delete self / delete superuser / delete role in use.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_user",
                {"username": "badmail", "email": "not-an-email"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_user",
                {"username": "newqa", "email": "x@example.com"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_create_user",
                {"username": "other", "email": "newqa@example.com"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_user",
                {"user_id": str(admin.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_user",
                {"user_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_role", {"role_id": role_id}, agent=admin_bot, user=admin
            )
        )

        # Update user.
        upd_user = await _approve_and_resume(
            "admin_update_user",
            {
                "user_id": user_id,
                "username": "newqa2",
                "email": "newqa2@example.com",
                "role_names": [],
            },
            agent=admin_bot,
            user=admin,
            call_id="u-user-1",
        )
        assert upd_user["username"] == "newqa2"
        assert upd_user["roles"] == []
        upd_user_audit = (
            await AuditLog.filter(action="update_user", resource_id=user_id)
            .order_by("-created_at")
            .first()
        )
        assert upd_user_audit is not None
        assert upd_user_audit.changes["before"]["roles"] == ["QA Role v2"]
        assert upd_user_audit.changes["after"]["roles"] == []

        # Delete user then delete now-unused role.
        del_user = await _approve_and_resume(
            "admin_delete_user",
            {"user_id": user_id},
            agent=admin_bot,
            user=admin,
            call_id="d-user-1",
        )
        assert del_user["success"] is True

        del_role = await _approve_and_resume(
            "admin_delete_role",
            {"role_id": role_id},
            agent=admin_bot,
            user=admin,
            call_id="d-role-1",
        )
        assert del_role["success"] is True

        # Additional error & edge branches for >= 95% branch coverage.
        other_admin = await _create_user("other_admin", is_superuser=True)
        _, other_admin_bot = await ensure_colsland_bot(other_admin)
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(other_admin.id), "username": "  "},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(other_admin.id), "username": "admin"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(other_admin.id), "email": "not-an-email"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(other_admin.id), "email": "  "},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(other_admin.id), "email": "admin@example.com"},
                agent=admin_bot,
                user=admin,
            )
        )
        # No-op user update.
        noop_u = await _approve_and_resume(
            "admin_update_user",
            {"user_id": str(other_admin.id)},
            agent=admin_bot,
            user=admin,
            call_id="u-user-noop",
        )
        assert noop_u["changed"] == []
        # Delete superuser blocked.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_delete_user",
                {"user_id": str(other_admin.id)},
                agent=admin_bot,
                user=admin,
            )
        )
        # Role update edge cases: missing role, duplicate name, unknown permission, no-op.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_role",
                {"role_id": str(uuid4())},
                agent=admin_bot,
                user=admin,
            )
        )
        r_a = await _approve_and_resume(
            "admin_create_role",
            {"name": "RoleA"},
            agent=admin_bot,
            user=admin,
            call_id="ra-1",
        )
        r_b = await _approve_and_resume(
            "admin_create_role",
            {"name": "RoleB"},
            agent=admin_bot,
            user=admin,
            call_id="rb-1",
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_role",
                {"role_id": r_a["id"], "name": "RoleB"},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_role",
                {"role_id": r_a["id"], "permissions": ["nonexistent:perm"]},
                agent=admin_bot,
                user=admin,
            )
        )
        noop_r = await _approve_and_resume(
            "admin_update_role",
            {"role_id": r_b["id"]},
            agent=admin_bot,
            user=admin,
            call_id="rb-noop",
        )
        assert noop_r["changed"] == []
        assert other_admin_bot is not None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_group_c1_admin_crud_regressions():
    await _init_db()
    try:
        from app.models.user import TeamMember
        from app.schemas.response import ResponseCode
        from app.services.colsland_bot_admin_crud_tools import _load_deletable_user
        from app.services.colsland_bot_platform_tools import BotPlatformToolContext

        admin = await _create_user("c1_admin", is_superuser=True)
        _, admin_bot = await ensure_colsland_bot(admin)
        await Team.create(id=uuid4(), name="C1 Admin Team", description="", owner=admin)

        # Finding 2: superuser delete guard uses CANNOT_DELETE_SUPERUSER / cannot_delete_superuser
        other_su = await _create_user("c1_other_su", is_superuser=True)
        ctx = BotPlatformToolContext(agent=admin_bot, user=admin)
        with pytest.raises(Exception) as exc_info:
            await _load_deletable_user({"user_id": str(other_su.id)}, ctx)
        assert exc_info.value.code == ResponseCode.CANNOT_DELETE_SUPERUSER
        assert exc_info.value.msg_key == "cannot_delete_superuser"

        # Finding 2: delete_user invokes delete_user_colsland_bot
        victim = await _create_user("c1_victim")
        with patch(
            "app.services.colsland_bot.delete_user_colsland_bot",
            new=AsyncMock(return_value=None),
        ) as mock_del_bot:
            res = await _approve_and_resume(
                "admin_delete_user",
                {"user_id": str(victim.id)},
                agent=admin_bot,
                user=admin,
                call_id="c1-del-victim",
            )
            assert res["success"] is True
            mock_del_bot.assert_awaited_once_with(victim.id)

        # Finding 1: admin_update_user refuses removing team:manage from team owner/admin
        tm_role = await Role.create(
            id=uuid4(), name="role_with_tm", description="has team:manage"
        )
        tm_perm, _ = await Permission.get_or_create(
            code="team:manage",
            defaults={"id": uuid4(), "scope": "team", "description": "team:manage"},
        )
        await tm_role.permissions.add(tm_perm)
        plain_role = await Role.create(
            id=uuid4(), name="role_no_tm", description="no team:manage"
        )
        kb_perm, _ = await Permission.get_or_create(
            code="kb:read",
            defaults={"id": uuid4(), "scope": "kb", "description": "kb:read"},
        )
        await plain_role.permissions.add(kb_perm)

        team_owner = await _create_user("c1_team_owner")
        await team_owner.roles.add(tm_role)
        team = await Team.create(
            id=uuid4(), name="C1 Team", description="", owner=team_owner
        )
        await TeamMember.create(id=uuid4(), team=team, user=team_owner, role="owner")
        blocked_upd = json.loads(
            await execute_colsland_bot_platform_tool(
                "admin_update_user",
                {"user_id": str(team_owner.id), "role_names": ["role_no_tm"]},
                agent=admin_bot,
                user=admin,
            )
        )
        assert "error" in blocked_upd
        refreshed_owner = await User.get(id=team_owner.id).prefetch_related("roles")
        assert [r.name for r in refreshed_owner.roles] == ["role_with_tm"]

        # Succeeds when replacement role still has team:manage
        ok_upd = await _approve_and_resume(
            "admin_update_user",
            {"user_id": str(team_owner.id), "role_names": ["role_with_tm"]},
            agent=admin_bot,
            user=admin,
            call_id="c1-upd-owner-ok",
        )
        assert ok_upd["success"] is True

        # Finding 3: admin_update_role validates ALL permission codes before mutating role
        role_edit = await Role.create(
            id=uuid4(), name="C1RoleOrig", description="orig desc"
        )
        await role_edit.permissions.add(kb_perm)
        identity = RuntimeToolIdentity(
            run_kind="agent",
            run_id=uuid4(),
            tool_call_id="c1-role-bad-perm",
            entrypoint="agent_chat",
            interactive=True,
        )
        with tool_identity_scope(identity):
            paused = await execute_colsland_bot_platform_tool(
                "admin_update_role",
                {
                    "role_id": str(role_edit.id),
                    "name": "C1RoleMutated",
                    "description": "mutated",
                    "permissions": ["kb:read", "does:not:exist"],
                },
                agent=admin_bot,
                user=admin,
            )
        assert isinstance(paused, ToolInteractionRequest)
        exec_id = paused.arguments["execution_id"]
        req_row = await ToolApprovalRequest.filter(
            execution_id=exec_id, status=ApprovalRequestStatus.PENDING
        ).first()
        assert req_row is not None
        await tool_approvals.decide_approval(
            req_row.id,
            admin,
            decision=ApprovalVote.APPROVE,
            reason="ok",
            idempotency_key="approve-c1-role-bad-perm",
        )
        with tool_identity_scope(identity):
            bad_role_upd = json.loads(
                await execute_colsland_bot_platform_tool(
                    "admin_update_role", {}, agent=admin_bot, user=admin
                )
            )
        assert "error" in bad_role_upd
        role_after = await Role.get(id=role_edit.id).prefetch_related("permissions")
        assert role_after.name == "C1RoleOrig"
        assert role_after.description == "orig desc"
        assert [p.code for p in role_after.permissions] == ["kb:read"]
    finally:
        await Tortoise.close_connections()
