from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from tortoise import Tortoise
from tortoise.context import TortoiseContext

from app.api import deps
from app.api.v1.endpoints import workflows
from app.services.workflow import definition_rules
from app.models.user import Permission, Role, Team, TeamMember, User
from app.models.workflow import (
    RunStatus,
    TriggerType,
    Workflow,
    WorkflowStatus,
    WorkflowVisibility,
)
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.workflow import (
    WorkflowCreate,
    WorkflowRunRequest,
    WorkflowUpdate,
    WorkflowVersionRestore,
)


class _Query:
    def __init__(self, result=None, *, count=0):
        self.result = result
        self.total = count
        self.calls = []

    def filter(self, *args, **kwargs):
        self.calls.append(("filter", args, kwargs))
        return self

    def exclude(self, *args, **kwargs):
        self.calls.append(("exclude", args, kwargs))
        return self

    def prefetch_related(self, *args):
        self.calls.append(("prefetch_related", args, {}))
        return self

    def offset(self, value):
        self.calls.append(("offset", (value,), {}))
        return self

    def limit(self, value):
        self.calls.append(("limit", (value,), {}))
        return self

    def order_by(self, *args):
        self.calls.append(("order_by", args, {}))
        return self

    async def first(self):
        return self.result

    async def count(self):
        return self.total

    def __await__(self):
        async def resolve():
            return self.result

        return resolve().__await__()


def _workflow(**overrides):
    values = {
        "id": uuid4(),
        "team_id": uuid4(),
        "name": "Approval flow",
        "description": "Routes approvals",
        "icon": None,
        "definition": {"nodes": [], "edges": []},
        "variables": [],
        "status": WorkflowStatus.DRAFT,
        "visibility": WorkflowVisibility.TEAM,
        "version": 3,
        "trigger_type": TriggerType.MANUAL,
        "trigger_config": {},
        "webhook_token": None,
        "embed_config": {},
        "run_count": 0,
        "success_count": 0,
        "fail_count": 0,
        "created_by_id": uuid4(),
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
        "save": AsyncMock(),
        "delete": AsyncMock(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _version(workflow_id, version=3, **overrides):
    values = {
        "id": uuid4(),
        "workflow_id": workflow_id,
        "version": version,
        "definition": {"nodes": [{"id": "saved"}]},
        "variables": [{"name": "query"}],
        "trigger_type": TriggerType.WEBHOOK,
        "trigger_config": {"enabled": True},
        "description": "Snapshot",
        "created_by_id": uuid4(),
        "created_at": datetime.now(UTC),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_retired_workflow_policy_routes_return_not_found():
    app = FastAPI()
    app.include_router(workflows.router, prefix="/api/v1/workflows")
    prefix = "/api/v1/workflows"
    retired = f"{prefix}/{uuid4()}/access-policy"

    with TestClient(app) as client:
        assert client.get(retired).status_code == 404
        assert client.put(retired, json={}).status_code == 404
        assert client.post(f"{retired}/evaluate").status_code == 404
        paths = client.get("/openapi.json").json()["paths"]

    assert f"{prefix}/{{workflow_id}}" in paths
    assert f"{prefix}/{{workflow_id}}/access-policy" not in paths
    assert f"{prefix}/{{workflow_id}}/access-policy/evaluate" not in paths


@pytest.mark.asyncio
async def test_workflow_routes_use_visibility_team_role_and_rbac(monkeypatch):
    async with TortoiseContext() as context:
        await context.init(
            db_url="sqlite://:memory:", modules={"models": ["app.models"]}
        )
        await Tortoise.generate_schemas()
        owner = await User.create(
            username="flow_owner", email="owner@example.test", hashed_password="unused"
        )
        member = await User.create(
            username="flow_member",
            email="member@example.test",
            hashed_password="unused",
        )
        team = await Team.create(name="Workflow team")
        membership = await TeamMember.create(team=team, user=member, role="member")
        private = await Workflow.create(team=team, name="Private", created_by=owner)
        shared = await Workflow.create(
            team=team,
            name="Shared",
            created_by=owner,
            visibility=WorkflowVisibility.TEAM,
        )
        public = await Workflow.create(
            team=team,
            name="Public",
            created_by=owner,
            visibility=WorkflowVisibility.PUBLIC,
        )
        # Simulate an upgraded database: the policy column remains, but the ORM
        # and route authorization must not consult even a non-empty policy.
        conn = context.connections.get("default")
        await conn.execute_query(
            "ALTER TABLE workflows ADD COLUMN access_policy TEXT NOT NULL DEFAULT '{}'"
        )
        await conn.execute_query(
            "UPDATE workflows SET access_policy = ? WHERE name = 'Shared'",
            [
                '{"operations":{"view":{"decision":"deny"},"publish":{"decision":"deny"}}}'
            ],
        )

        role = await Role.create(name="Workflow permissions")
        for code in ("team:read", "workflow:read"):
            await role.permissions.add(
                await Permission.create(code=code, scope="global")
            )
        await member.roles.add(role)

        async def current_user():
            return await User.get(id=member.id).prefetch_related("roles__permissions")

        app = FastAPI()
        app.include_router(workflows.router, prefix="/workflows")
        app.dependency_overrides[deps.get_current_active_user] = current_user
        monkeypatch.setattr(workflows.AuditLogService, "log", AsyncMock())

        @app.exception_handler(BusinessError)
        async def handle_business_error(_, exc):
            return JSONResponse(
                status_code=exc.status_code, content={"key": exc.msg_key}
            )

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://api/workflows/"
        ) as client:
            shared_read = await client.get(f"/{shared.id}")
            assert shared_read.status_code == 200, shared_read.text
            publish_path = f"/{shared.id}/publish"
            missing_rbac = await client.post(publish_path)
            assert missing_rbac.status_code == 403
            assert missing_rbac.json()["key"] == "operation_not_permitted"

            await role.permissions.add(
                await Permission.create(code="workflow:publish", scope="global")
            )
            not_admin = await client.post(publish_path)
            assert not_admin.status_code == 403
            assert not_admin.json()["key"] == "team_admin_required"

            membership.role = "admin"
            await membership.save(update_fields=["role"])
            hidden = await client.get(f"/{private.id}")
            assert hidden.status_code == 403
            assert hidden.json()["key"] == "workflow_access_denied"
            assert (await client.post(publish_path)).status_code == 200

            await membership.delete()
            outside = await client.get(f"/{public.id}")
            assert outside.status_code == 403
            assert outside.json()["key"] == "not_team_member"


@pytest.mark.anyio
async def test_create_workflow_checks_scope_rejects_duplicate_name():
    team_id = uuid4()
    user = SimpleNamespace(id=uuid4())
    scoped = AsyncMock()

    with (
        patch.object(workflows, "check_team_permission", scoped),
        patch.object(workflows.Workflow, "filter", return_value=_Query(object())),
        patch.object(workflows.Workflow, "create", new=AsyncMock()) as create,
    ):
        with pytest.raises(BusinessError) as error:
            await workflows.create_workflow(
                workflow_in=WorkflowCreate(team_id=team_id, name="Existing"),
                request=MagicMock(),
                current_user=user,
            )

    assert error.value.code == ResponseCode.DUPLICATE_NAME
    scoped.assert_awaited_once_with(team_id, user, "workflow:create")
    create.assert_not_awaited()


@pytest.mark.anyio
async def test_create_workflow_persists_default_definition_and_audits():
    team_id = uuid4()
    user = SimpleNamespace(id=uuid4())
    request = MagicMock()
    team = SimpleNamespace(id=team_id)
    created = _workflow(team_id=team_id, created_by_id=user.id)
    reloaded = _workflow(id=created.id, team_id=team_id, created_by_id=user.id)

    with (
        patch.object(
            workflows, "check_team_permission", new=AsyncMock(return_value=team)
        ),
        patch.object(workflows.Workflow, "filter", return_value=_Query(None)),
        patch.object(
            workflows.Workflow, "create", new=AsyncMock(return_value=created)
        ) as create,
        patch.object(workflows.Workflow, "get", return_value=_Query(reloaded)),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()) as audit,
    ):
        response = await workflows.create_workflow(
            workflow_in=WorkflowCreate(
                team_id=team_id,
                name="Approval flow",
                description="Routes approvals",
                visibility="team",
            ),
            request=request,
            current_user=user,
        )

    persisted = create.await_args.kwargs
    assert persisted["team"] is team
    assert persisted["created_by"] is user
    assert persisted["definition"]["nodes"][0]["type"] == "user_input"
    assert (
        persisted["definition"]["nodes"][0]["data"]["parameters"][0]["name"] == "query"
    )
    assert response["data"]["id"] == created.id
    audit.assert_awaited_once()


@pytest.mark.anyio
async def test_update_workflow_rejects_duplicate_name_before_persisting():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()

    with (
        patch.object(
            workflows, "check_workflow_access", new=AsyncMock(return_value=workflow)
        ),
        patch.object(workflows, "check_team_permission", new=AsyncMock()) as scoped,
        patch.object(workflows.Workflow, "filter", return_value=_Query(object())),
    ):
        with pytest.raises(BusinessError) as error:
            await workflows.update_workflow(
                workflow_id=workflow.id,
                workflow_in=WorkflowUpdate(name="Existing"),
                request=MagicMock(),
                current_user=user,
            )

    assert error.value.msg_key == "workflow_name_exists"
    scoped.assert_awaited_once_with(workflow.team_id, user, "workflow:update")
    workflow.save.assert_not_awaited()


@pytest.mark.anyio
async def test_update_workflow_applies_fields_and_increments_version():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    reloaded = _workflow(id=workflow.id, team_id=workflow.team_id, version=4)
    access = AsyncMock(return_value=workflow)

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows, "check_team_permission", new=AsyncMock()) as scoped,
        patch.object(workflows.Workflow, "filter", return_value=_Query(None)),
        patch.object(workflows.Workflow, "get", return_value=_Query(reloaded)),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()),
    ):
        response = await workflows.update_workflow(
            workflow_id=workflow.id,
            workflow_in=WorkflowUpdate(
                name="Updated",
                description="New description",
                icon="bolt",
                definition={"nodes": [{"id": "start"}]},
                variables=[{"name": "query"}],
                trigger_type=TriggerType.WEBHOOK,
                trigger_config={"enabled": True},
                visibility="public",
                embed_config={"theme": "dark"},
            ),
            request=MagicMock(),
            current_user=user,
        )

    access.assert_awaited_once_with(workflow.id, user, require_write=True)
    scoped.assert_awaited_once_with(workflow.team_id, user, "workflow:update")
    assert workflow.name == "Updated"
    assert workflow.version == 4
    assert workflow.visibility == WorkflowVisibility.PUBLIC
    workflow.save.assert_awaited_once()
    assert response["data"]["version"] == 4


@pytest.mark.anyio
async def test_publish_snapshots_once_and_transitions_status():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    access = AsyncMock(return_value=workflow)
    create_version = AsyncMock()

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows.WorkflowVersion, "filter", return_value=_Query(None)),
        patch.object(workflows.WorkflowVersion, "create", new=create_version),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()),
    ):
        response = await workflows.publish_workflow(workflow.id, MagicMock(), user)

    access.assert_awaited_once_with(workflow.id, user, require_write=True)
    create_version.assert_awaited_once()
    assert create_version.await_args.kwargs["definition"] == workflow.definition
    assert workflow.status == WorkflowStatus.PUBLISHED
    workflow.save.assert_awaited_once()
    assert response["data"]["status"] == WorkflowStatus.PUBLISHED


@pytest.mark.anyio
async def test_publish_reuses_existing_snapshot():
    workflow = _workflow()
    create_version = AsyncMock()

    with (
        patch.object(
            workflows, "check_workflow_access", new=AsyncMock(return_value=workflow)
        ),
        patch.object(
            workflows.WorkflowVersion, "filter", return_value=_Query(object())
        ),
        patch.object(workflows.WorkflowVersion, "create", new=create_version),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()),
    ):
        await workflows.publish_workflow(
            workflow.id, MagicMock(), SimpleNamespace(id=uuid4())
        )

    create_version.assert_not_awaited()
    assert workflow.status == WorkflowStatus.PUBLISHED
    workflow.save.assert_awaited_once()


@pytest.mark.anyio
async def test_regenerate_webhook_token_checks_permission_before_persisting():
    workflow = _workflow()
    permission_error = BusinessError(msg_key="operation_not_permitted")

    with (
        patch.object(
            workflows, "check_workflow_access", new=AsyncMock(return_value=workflow)
        ),
        patch.object(
            workflows,
            "check_team_permission",
            new=AsyncMock(side_effect=permission_error),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await workflows.regenerate_webhook_token(
                workflow.id, MagicMock(), SimpleNamespace(id=uuid4())
            )

    assert error.value.msg_key == "operation_not_permitted"
    assert workflow.webhook_token is None
    workflow.save.assert_not_awaited()


@pytest.mark.anyio
async def test_run_workflow_dispatches_mocked_runtime_and_records_audit():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow(status=WorkflowStatus.PUBLISHED)
    run = SimpleNamespace(
        id=uuid4(),
        workflow_id=workflow.id,
        status=RunStatus.PENDING,
        created_at=datetime.now(UTC),
        started_at=None,
        finished_at=None,
        total_duration_ms=None,
    )
    task = MagicMock()

    with (
        patch.object(
            workflows, "check_workflow_access", new=AsyncMock(return_value=workflow)
        ),
        patch.object(workflows.WorkflowRun, "create", new=AsyncMock(return_value=run)),
        patch("app.tasks.workflow.run_workflow_task", task),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()) as audit,
    ):
        response = await workflows.run_workflow(
            workflow.id,
            WorkflowRunRequest(inputs={"query": "hello"}),
            SimpleNamespace(base_url="http://testserver/"),
            user,
        )

    task.delay.assert_called_once_with(
        run_id=str(run.id),
        workflow_id=str(workflow.id),
        inputs={"query": "hello"},
        user_id=str(user.id),
        team_id=str(workflow.team_id),
    )
    audit.assert_awaited_once()
    assert response["data"]["run_id"] == str(run.id)


@pytest.mark.anyio
async def test_run_workflow_rejects_draft_and_maps_persistence_failure():
    user = SimpleNamespace(id=uuid4())
    draft = _workflow()

    with patch.object(
        workflows, "check_workflow_access", new=AsyncMock(return_value=draft)
    ):
        with pytest.raises(BusinessError) as unpublished:
            await workflows.run_workflow(
                draft.id, WorkflowRunRequest(), MagicMock(), user
            )

    assert unpublished.value.status_code == 403
    assert unpublished.value.msg_key == "workflow_not_published"

    published = _workflow(status=WorkflowStatus.PUBLISHED)
    with (
        patch.object(
            workflows, "check_workflow_access", new=AsyncMock(return_value=published)
        ),
        patch.object(
            workflows.WorkflowRun,
            "create",
            new=AsyncMock(side_effect=RuntimeError("database unavailable")),
        ),
    ):
        with pytest.raises(BusinessError) as failed:
            await workflows.run_workflow(
                published.id, WorkflowRunRequest(), MagicMock(), user
            )

    assert failed.value.code == ResponseCode.INTERNAL_ERROR
    assert failed.value.msg_key == "workflow_execution_error"


@pytest.mark.anyio
async def test_version_detail_not_found_and_restore_persists_snapshots():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    saved = _version(workflow.id, version=2, trigger_config=None)
    reloaded = _workflow(id=workflow.id, team_id=workflow.team_id, version=4)
    access = AsyncMock(return_value=workflow)
    create_version = AsyncMock()

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows.WorkflowVersion, "filter", return_value=_Query(None)),
    ):
        with pytest.raises(BusinessError) as missing:
            await workflows.get_workflow_version(workflow.id, 99, user)

    assert missing.value.status_code == 404
    assert missing.value.msg_key == "workflow_version_not_found"

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows, "check_team_permission", new=AsyncMock()) as scoped,
        patch.object(workflows.WorkflowVersion, "filter", return_value=_Query(saved)),
        patch.object(workflows.WorkflowVersion, "create", new=create_version),
        patch.object(workflows.Workflow, "get", return_value=_Query(reloaded)),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()),
    ):
        response = await workflows.restore_workflow_version(
            workflow.id,
            2,
            WorkflowVersionRestore(description="Rollback"),
            MagicMock(),
            user,
        )

    scoped.assert_awaited_once_with(workflow.team_id, user, "workflow:update")
    assert create_version.await_count == 2
    assert workflow.definition == saved.definition
    assert workflow.trigger_config == {}
    assert workflow.version == 4
    workflow.save.assert_awaited_once()
    assert create_version.await_args.kwargs["description"] == "Rollback"
    assert response["data"]["version"] == 4


@pytest.mark.anyio
async def test_update_workflow_rejects_invalid_pause_approvers():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    access = AsyncMock(return_value=workflow)
    definition = {
        "nodes": [
            {
                "id": "pause-1",
                "type": "pause",
                "data": {
                    "pauseConfig": {
                        "mode": "approval",
                        "approverIds": ["not-a-member"],
                    }
                },
            }
        ]
    }

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows, "check_team_permission", new=AsyncMock()),
        patch.object(
            workflows,
            "validate_pause_approvers",
            new=AsyncMock(return_value=["not-a-member"]),
        ),
    ):
        with pytest.raises(BusinessError) as exc_info:
            await workflows.update_workflow(
                workflow_id=workflow.id,
                workflow_in=WorkflowUpdate(definition=definition),
                request=MagicMock(),
                current_user=user,
            )

    assert exc_info.value.code == ResponseCode.VALIDATION_ERROR
    assert exc_info.value.status_code == 400
    assert exc_info.value.msg_key == "workflow_pause_invalid_approvers"
    assert exc_info.value.kwargs["users"] == "not-a-member"


@pytest.mark.anyio
async def test_update_workflow_rejects_pause_node_inside_a_loop():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    access = AsyncMock(return_value=workflow)
    definition = {
        "nodes": [
            {"id": "loop-1", "type": "loop", "data": {}},
            {
                "id": "pause-1",
                "type": "pause",
                "data": {"parentId": "loop-1", "pauseConfig": {"mode": "approval"}},
            },
        ]
    }

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows, "check_team_permission", new=AsyncMock()),
    ):
        with pytest.raises(BusinessError) as exc_info:
            await workflows.update_workflow(
                workflow_id=workflow.id,
                workflow_in=WorkflowUpdate(definition=definition),
                request=MagicMock(),
                current_user=user,
            )

    assert exc_info.value.code == ResponseCode.VALIDATION_ERROR
    assert exc_info.value.status_code == 400
    assert exc_info.value.msg_key == "workflow_pause_inside_container"
    # The offending node is named so the editor can point at it.
    assert exc_info.value.kwargs["node"] == "pause-1"


@pytest.mark.anyio
async def test_update_workflow_rejects_approval_tool_inside_a_loop():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    access = AsyncMock(return_value=workflow)
    tool = SimpleNamespace(approval_policy={"default_decision": "require_approval"})
    definition = {
        "nodes": [
            {"id": "iteration-1", "type": "iteration", "data": {}},
            {
                "id": "tool-1",
                "type": "tool",
                "data": {
                    "parentId": "iteration-1",
                    "toolConfig": {"toolId": str(uuid4())},
                },
            },
        ]
    }

    class _Query:
        async def first(self):
            return tool

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows, "check_team_permission", new=AsyncMock()),
        patch.object(
            definition_rules,
            "Tool",
            SimpleNamespace(filter=lambda **_kwargs: _Query()),
        ),
    ):
        with pytest.raises(BusinessError) as exc_info:
            await workflows.update_workflow(
                workflow_id=workflow.id,
                workflow_in=WorkflowUpdate(definition=definition),
                request=MagicMock(),
                current_user=user,
            )

    assert exc_info.value.msg_key == "workflow_approval_inside_container"
    assert exc_info.value.kwargs["node"] == "tool-1"
    workflow.save.assert_not_awaited()


@pytest.mark.anyio
async def test_update_workflow_accepts_valid_pause_approvers():
    user = SimpleNamespace(id=uuid4())
    workflow = _workflow()
    access = AsyncMock(return_value=workflow)
    definition = {
        "nodes": [
            {
                "id": "pause-1",
                "type": "pause",
                "data": {
                    "pauseConfig": {
                        "mode": "approval",
                        "approverIds": ["valid-member"],
                    }
                },
            }
        ]
    }

    with (
        patch.object(workflows, "check_workflow_access", access),
        patch.object(workflows, "check_team_permission", new=AsyncMock()),
        patch.object(workflows.Workflow, "filter", return_value=_Query(None)),
        patch.object(workflows.Workflow, "get", return_value=_Query(workflow)),
        patch.object(workflows.AuditLogService, "log", new=AsyncMock()),
        patch.object(
            workflows, "validate_pause_approvers", new=AsyncMock(return_value=[])
        ),
    ):
        response = await workflows.update_workflow(
            workflow_id=workflow.id,
            workflow_in=WorkflowUpdate(definition=definition),
            request=MagicMock(),
            current_user=user,
        )

    assert response["data"]["version"] == workflow.version
    assert workflow.definition == definition
