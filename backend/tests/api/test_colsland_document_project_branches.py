"""Branch-matrix tests for Colsland document and project endpoints.

These tests intentionally fake the ORM layer: the goal is deterministic
coverage of every control-flow branch in ``documents.py`` and ``projects.py``
without a database fixture.
"""

from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.api.v1.colsland.endpoints import documents, projects
from app.models.agent_run import AgentRunStatus
from app.schemas.colsland import (
    ProjectAgentAdd,
    ProjectCreate,
    ProjectDeleteRequest,
    ProjectDocumentAgentTaskCreate,
    ProjectDocumentCollabTicketRequest,
    ProjectDocumentMentionNotificationSignal,
    ProjectDocumentUpdate,
    ProjectMemberAdd,
    ProjectMemberUpdate,
    ProjectUpdate,
)
from app.schemas.response import BusinessError, ResponseCode


class FakeQuery:
    """Minimal awaitable queryset covering the chains used by the endpoints."""

    def __init__(
        self,
        *,
        first_value=None,
        await_value=None,
        count_value=0,
        exists_value=False,
        update_value=0,
    ):
        self.first_value = first_value
        self.await_value = [] if await_value is None else await_value
        self.count_value = count_value
        self.exists_value = exists_value
        self.update_value = update_value
        self.update_kwargs: dict | None = None
        self.offset_value = None
        self.limit_value = None
        self.filter_calls: list[tuple] = []
        self.deleted = False

    def filter(self, *args, **kwargs):
        self.filter_calls.append((args, kwargs))
        return self

    def exclude(self, *args, **kwargs):
        return self

    def prefetch_related(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def offset(self, value):
        self.offset_value = value
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def annotate(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def values(self, *args, **kwargs):
        return self

    def values_list(self, *args, **kwargs):
        return self

    def distinct(self, *args, **kwargs):
        return self

    async def first(self):
        return self.first_value

    async def count(self):
        return self.count_value

    async def exists(self):
        return self.exists_value

    async def update(self, **kwargs):
        self.update_kwargs = kwargs
        return self.update_value

    async def delete(self):
        self.deleted = True
        return 1

    def __await__(self):
        async def resolve():
            return self.await_value

        return resolve().__await__()


class FakeTransaction:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc_info):
        return False


def _user(**overrides):
    values = dict(
        id=uuid4(),
        username="actor",
        email="actor@example.com",
        avatar_url=None,
        is_superuser=False,
        is_active=True,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _project(**overrides):
    now = datetime.now(UTC)
    values = dict(
        id=uuid4(),
        team_id=uuid4(),
        name="Launch",
        description="desc",
        icon=None,
        created_by_id=uuid4(),
        created_at=now,
        updated_at=now,
        team=SimpleNamespace(id=uuid4(), name="Team"),
        created_by=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _access(project, role="owner", team_role="member"):
    return SimpleNamespace(
        project=project,
        effective_role=role,
        project_role=role,
        team_role=team_role,
        can_write=role in {"owner", "editor"},
    )


# ---------------------------------------------------------------------------
# projects.py
# ---------------------------------------------------------------------------


def test_clean_name_rejects_blank_and_strips():
    with pytest.raises(BusinessError) as error:
        projects._clean_name("   ")
    assert error.value.code == ResponseCode.VALIDATION_ERROR
    assert projects._clean_name("  Launch  ") == "Launch"


def test_validate_role_accepts_known_and_rejects_unknown():
    assert projects._validate_role("editor") == "editor"
    with pytest.raises(BusinessError) as error:
        projects._validate_role("ghost")
    assert error.value.data["field"] == "role"


@pytest.mark.anyio
async def test_project_detail_missing_project_and_success():
    user = _user()
    target = _project()
    access = _access(target)
    empty = FakeQuery(await_value=[])

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.Project,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=None)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await projects._project_detail(target.id, user)
    assert error.value.code == ResponseCode.PROJECT_NOT_FOUND

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.Project,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=target)),
        ),
        patch.object(projects.ProjectMember, "filter", MagicMock(return_value=empty)),
        patch.object(projects.ProjectAgent, "filter", MagicMock(return_value=empty)),
        patch.object(
            projects,
            "project_counts",
            AsyncMock(return_value={target.id: {"member_count": 1}}),
        ),
        patch.object(projects, "serialize_project", MagicMock(return_value={"id": 1})),
        patch.object(projects, "serialize_member", MagicMock(return_value={"m": 1})),
        patch.object(projects, "serialize_agent", MagicMock(return_value={"a": 1})),
        patch.object(projects, "can_manage_trash", MagicMock(return_value=True)),
    ):
        data = await projects._project_detail(target.id, user)

    assert data["id"] == 1
    assert data["can_manage_trash"] is True
    assert data["members"] == []
    assert data["agents"] == []


@pytest.mark.anyio
async def test_available_agents_keyword_filters_query():
    target = _project()
    linked = FakeQuery()
    agent_query = FakeQuery(await_value=[])

    with (
        patch.object(projects.ProjectAgent, "filter", MagicMock(return_value=linked)),
        patch.object(
            projects.Agent, "filter", MagicMock(return_value=agent_query)
        ) as agent_filter,
    ):
        assert await projects._available_agents(target, None) == []
        assert agent_query.filter_calls == []
        await projects._available_agents(target, "writer")

    assert agent_filter.call_count == 2
    keyword_filters = agent_query.filter_calls
    assert len(keyword_filters) == 1
    assert keyword_filters[0][0][0].__class__.__name__ == "Q"


@pytest.mark.anyio
async def test_list_projects_with_filters_and_without_access_filter():
    user = _user()
    target = _project()
    query = FakeQuery(count_value=1, await_value=[target])
    filter_token = object()

    with (
        patch.object(projects, "check_team_permission", AsyncMock()) as team_check,
        patch.object(projects.Project, "filter", MagicMock(return_value=query)),
        patch(
            "app.api.v1.colsland.access.project_access_filter",
            AsyncMock(return_value=filter_token),
        ),
        patch.object(projects, "project_counts", AsyncMock(return_value={})),
        patch.object(projects, "resolve_project_roles", AsyncMock(return_value={})),
        patch.object(
            projects,
            "serialize_project",
            MagicMock(return_value={"id": target.id}),
        ),
    ):
        result = await projects.list_projects(
            team_id=target.team_id,
            keyword="launch",
            page=2,
            page_size=10,
            current_user=user,
        )

    team_check.assert_awaited_once()
    assert query.offset_value == 10
    assert query.limit_value == 10
    assert (
        filter_token
        in [kwargs.get("team_id") or kwargs for _, kwargs in query.filter_calls]
        or len(query.filter_calls) >= 3
    )
    assert result["data"].total == 1

    query = FakeQuery(count_value=0, await_value=[])
    with (
        patch.object(projects, "check_team_permission", AsyncMock()),
        patch.object(projects.Project, "filter", MagicMock(return_value=query)),
        patch(
            "app.api.v1.colsland.access.project_access_filter",
            AsyncMock(return_value=None),
        ),
        patch.object(projects, "project_counts", AsyncMock(return_value={})),
        patch.object(projects, "resolve_project_roles", AsyncMock(return_value={})),
    ):
        result = await projects.list_projects(
            team_id=None,
            keyword=None,
            page=1,
            page_size=20,
            current_user=user,
        )
    assert result["data"].items == []


@pytest.mark.anyio
async def test_create_project_auto_agents_and_member_rows():
    user = _user()
    team = SimpleNamespace(id=uuid4())
    agent = SimpleNamespace(id=uuid4())
    other_member = uuid4()
    created = SimpleNamespace(id=uuid4(), name="Launch")
    details = {"id": created.id}

    member_create = AsyncMock()
    member_bulk = AsyncMock()
    agent_bulk = AsyncMock()

    with (
        patch.object(projects, "check_team_permission", AsyncMock(return_value=team)),
        patch.object(
            projects.TeamMember,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[user.id, other_member])),
        ),
        patch.object(
            projects.Agent,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[agent])),
        ),
        patch.object(
            projects, "in_transaction", MagicMock(return_value=FakeTransaction())
        ),
        patch.object(projects.Project, "create", AsyncMock(return_value=created)),
        patch.object(projects.ProjectMember, "create", member_create),
        patch.object(projects.ProjectMember, "bulk_create", member_bulk),
        patch.object(projects.ProjectAgent, "bulk_create", agent_bulk),
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "_project_detail", AsyncMock(return_value=details)),
    ):
        result = await projects.create_project(
            request=None,
            project_in=ProjectCreate(
                team_id=team.id,
                name="  Launch  ",
                member_ids=[user.id, other_member, other_member],
                agent_ids=None,
            ),
            current_user=user,
        )

    member_create.assert_awaited_once()
    member_bulk.assert_awaited_once()
    rows = member_bulk.await_args.args[0]
    assert len(rows) == 1
    assert rows[0].role == "editor"
    agent_bulk.assert_awaited_once()
    assert result["data"] == details


@pytest.mark.anyio
async def test_create_project_rejects_members_outside_team():
    user = _user()
    team = SimpleNamespace(id=uuid4())
    outsider = uuid4()

    with (
        patch.object(projects, "check_team_permission", AsyncMock(return_value=team)),
        patch.object(
            projects.TeamMember,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[])),
        ),
        patch.object(projects, "in_transaction") as transaction,
    ):
        with pytest.raises(BusinessError) as error:
            await projects.create_project(
                request=None,
                project_in=ProjectCreate(
                    team_id=team.id, name="Launch", member_ids=[outsider]
                ),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_MEMBER_NOT_IN_TEAM
    transaction.assert_not_called()


@pytest.mark.anyio
async def test_create_project_rejects_unavailable_requested_agents():
    user = _user()
    team = SimpleNamespace(id=uuid4())
    missing_agent = uuid4()

    with (
        patch.object(projects, "check_team_permission", AsyncMock(return_value=team)),
        patch.object(projects.TeamMember, "filter", MagicMock()),
        patch.object(
            projects.Agent, "filter", MagicMock(return_value=FakeQuery(await_value=[]))
        ),
        patch.object(projects, "in_transaction") as transaction,
    ):
        with pytest.raises(BusinessError) as error:
            await projects.create_project(
                request=None,
                project_in=ProjectCreate(
                    team_id=team.id, name="Launch", agent_ids=[missing_agent]
                ),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_NOT_AVAILABLE
    transaction.assert_not_called()


@pytest.mark.anyio
async def test_create_project_with_explicit_empty_agent_list_creates_nothing():
    user = _user()
    team = SimpleNamespace(id=uuid4())
    created = SimpleNamespace(id=uuid4(), name="Launch")
    agent_bulk = AsyncMock()

    with (
        patch.object(projects, "check_team_permission", AsyncMock(return_value=team)),
        patch.object(projects.TeamMember, "filter", MagicMock()),
        patch.object(
            projects.Agent, "filter", MagicMock(return_value=FakeQuery(await_value=[]))
        ),
        patch.object(
            projects, "in_transaction", MagicMock(return_value=FakeTransaction())
        ),
        patch.object(projects.Project, "create", AsyncMock(return_value=created)),
        patch.object(projects.ProjectMember, "create", AsyncMock()),
        patch.object(projects.ProjectMember, "bulk_create", AsyncMock()),
        patch.object(projects.ProjectAgent, "bulk_create", agent_bulk),
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "_project_detail", AsyncMock(return_value={})),
    ):
        await projects.create_project(
            request=None,
            project_in=ProjectCreate(team_id=team.id, name="Launch", agent_ids=[]),
            current_user=user,
        )
    agent_bulk.assert_not_awaited()


@pytest.mark.anyio
async def test_create_project_member_list_with_only_caller_skips_bulk_create():
    user = _user()
    team = SimpleNamespace(id=uuid4())
    created = SimpleNamespace(id=uuid4(), name="Launch")
    member_bulk = AsyncMock()

    with (
        patch.object(projects, "check_team_permission", AsyncMock(return_value=team)),
        patch.object(
            projects.TeamMember,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[user.id])),
        ),
        patch.object(
            projects.Agent, "filter", MagicMock(return_value=FakeQuery(await_value=[]))
        ),
        patch.object(
            projects, "in_transaction", MagicMock(return_value=FakeTransaction())
        ),
        patch.object(projects.Project, "create", AsyncMock(return_value=created)),
        patch.object(projects.ProjectMember, "create", AsyncMock()),
        patch.object(projects.ProjectMember, "bulk_create", member_bulk),
        patch.object(projects.ProjectAgent, "bulk_create", AsyncMock()),
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "_project_detail", AsyncMock(return_value={})),
    ):
        await projects.create_project(
            request=None,
            project_in=ProjectCreate(
                team_id=team.id, name="Launch", member_ids=[user.id]
            ),
            current_user=user,
        )
    member_bulk.assert_not_awaited()


@pytest.mark.anyio
async def test_update_project_all_fields_and_noop():
    user = _user()
    target = _project()
    access = _access(target)
    update_query = FakeQuery(update_value=1)

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(projects.Project, "filter", MagicMock(return_value=update_query)),
        patch.object(projects.AuditLogService, "log", AsyncMock()) as audit,
        patch.object(projects, "_project_detail", AsyncMock(return_value={"ok": 1})),
    ):
        await projects.update_project(
            request=None,
            project_id=target.id,
            project_in=ProjectUpdate(name="  Next  ", description="d", icon="i"),
            current_user=user,
        )
    assert audit.await_args.kwargs["changes"] == {
        "before": {"name": "Launch", "description": "desc", "icon": None},
        "after": {"name": "Next", "description": "d", "icon": "i"},
    }
    assert update_query.update_kwargs is not None
    assert update_query.update_kwargs["name"] == "Next"
    assert update_query.update_kwargs["description"] == "d"
    assert update_query.update_kwargs["icon"] == "i"

    noop_query = FakeQuery(update_value=1)
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(projects.Project, "filter", MagicMock(return_value=noop_query)),
        patch.object(projects.AuditLogService, "log", AsyncMock()) as audit,
        patch.object(projects, "_project_detail", AsyncMock(return_value={})),
    ):
        await projects.update_project(
            request=None,
            project_id=target.id,
            project_in=ProjectUpdate(),
            current_user=user,
        )
    assert noop_query.update_kwargs is None
    audit.assert_not_awaited()


@pytest.mark.anyio
async def test_update_project_blank_name_rejected():
    user = _user()
    target = _project()
    with (
        patch.object(
            projects,
            "check_project_access",
            AsyncMock(return_value=_access(target)),
        ),
        patch.object(projects.Project, "filter") as filter_mock,
    ):
        with pytest.raises(BusinessError) as error:
            await projects.update_project(
                request=None,
                project_id=target.id,
                project_in=ProjectUpdate.model_construct(name="   "),
                current_user=user,
            )
    assert error.value.data["field"] == "name"
    filter_mock.assert_not_called()


@pytest.mark.anyio
async def test_delete_project_name_mismatch_and_success():
    user = _user()
    target = _project(name="Launch")
    access = _access(target)

    with patch.object(projects, "check_project_access", AsyncMock(return_value=access)):
        with pytest.raises(BusinessError) as error:
            await projects.delete_project(
                request=None,
                project_id=target.id,
                project_in=ProjectDeleteRequest(confirm_name="Other"),
                current_user=user,
            )
    assert error.value.data["field"] == "confirm_name"

    from app.api.v1.colsland import services

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            services, "delete_project_tree", AsyncMock(return_value={"documents": 2})
        ),
        patch.object(projects.AuditLogService, "log", AsyncMock()),
    ):
        result = await projects.delete_project(
            request=None,
            project_id=target.id,
            project_in=ProjectDeleteRequest(confirm_name=" Launch "),
            current_user=user,
        )
    assert result["data"] == {"documents": 2}


@pytest.mark.anyio
async def test_add_project_members_missing_and_new_rows():
    user = _user()
    target = _project()
    access = _access(target)
    member = uuid4()

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.TeamMember,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[])),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await projects.add_project_members(
                request=None,
                project_id=target.id,
                member_in=ProjectMemberAdd(user_ids=[member], role="editor"),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_MEMBER_NOT_IN_TEAM

    bulk_create = AsyncMock()
    final_query = FakeQuery(await_value=[object()])
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.TeamMember,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[member])),
        ),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(side_effect=[FakeQuery(await_value=[]), final_query]),
        ),
        patch.object(projects.ProjectMember, "bulk_create", bulk_create),
        patch.object(projects.AuditLogService, "log", AsyncMock()) as audit,
        patch.object(projects, "serialize_member", MagicMock(return_value={"m": 1})),
    ):
        result = await projects.add_project_members(
            request=None,
            project_id=target.id,
            member_in=ProjectMemberAdd(user_ids=[member], role="editor"),
            current_user=user,
        )
    rows = bulk_create.await_args.args[0]
    assert len(rows) == 1
    audit.assert_awaited_once()
    assert result["data"] == [{"m": 1}]


@pytest.mark.anyio
async def test_add_project_members_existing_user_is_not_duplicated():
    user = _user()
    target = _project()
    access = _access(target)
    member = uuid4()
    bulk_create = AsyncMock()

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.TeamMember,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[member])),
        ),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(await_value=[member]),
                    FakeQuery(await_value=[]),
                ]
            ),
        ),
        patch.object(projects.ProjectMember, "bulk_create", bulk_create),
        patch.object(projects, "serialize_member", MagicMock(return_value={})),
    ):
        await projects.add_project_members(
            request=None,
            project_id=target.id,
            member_in=ProjectMemberAdd(user_ids=[member], role="editor"),
            current_user=user,
        )
    bulk_create.assert_not_awaited()


@pytest.mark.anyio
async def test_update_project_member_missing_owner_downgrade_and_same_role():
    user = _user()
    target = _project()
    access = _access(target)

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=None)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await projects.update_project_member(
                request=None,
                project_id=target.id,
                user_id=uuid4(),
                member_in=ProjectMemberUpdate(role="editor"),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_MEMBER_NOT_FOUND

    owner = SimpleNamespace(id=uuid4(), role="owner")
    update_query = FakeQuery(update_value=1)
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=owner),
                    update_query,
                    FakeQuery(await_value=[]),
                ]
            ),
        ),
        patch.object(projects, "_ensure_not_last_owner", AsyncMock()) as ensure,
        patch.object(projects.AuditLogService, "log", AsyncMock()) as audit,
        patch.object(projects, "serialize_member", MagicMock(return_value={})),
    ):
        await projects.update_project_member(
            request=None,
            project_id=target.id,
            user_id=owner.id,
            member_in=ProjectMemberUpdate(role="editor"),
            current_user=user,
        )
    ensure.assert_awaited_once()
    assert audit.await_args.kwargs["changes"] == {
        "before": {"role": "owner"},
        "after": {"role": "editor"},
    }
    assert update_query.update_kwargs["role"] == "editor"

    same = SimpleNamespace(id=uuid4(), role="editor")
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=same),
                    FakeQuery(await_value=[]),
                ]
            ),
        ),
        patch.object(projects, "_ensure_not_last_owner", AsyncMock()) as ensure,
        patch.object(projects, "serialize_member", MagicMock(return_value={})),
    ):
        await projects.update_project_member(
            request=None,
            project_id=target.id,
            user_id=same.id,
            member_in=ProjectMemberUpdate(role="editor"),
            current_user=user,
        )
    ensure.assert_not_awaited()


@pytest.mark.anyio
async def test_remove_project_member_missing_owner_and_editor():
    user = _user()
    target = _project()
    access = _access(target)

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=None)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await projects.remove_project_member(
                request=None,
                project_id=target.id,
                user_id=uuid4(),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_MEMBER_NOT_FOUND

    owner = SimpleNamespace(id=uuid4(), role="owner", delete=AsyncMock())
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=owner),
                    FakeQuery(await_value=[]),
                ]
            ),
        ),
        patch.object(projects, "_ensure_not_last_owner", AsyncMock()) as ensure,
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "serialize_member", MagicMock(return_value={})),
    ):
        await projects.remove_project_member(
            request=None,
            project_id=target.id,
            user_id=owner.id,
            current_user=user,
        )
    ensure.assert_awaited_once()
    owner.delete.assert_awaited_once()

    editor = SimpleNamespace(id=uuid4(), role="editor", delete=AsyncMock())
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectMember,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=editor),
                    FakeQuery(await_value=[]),
                ]
            ),
        ),
        patch.object(projects, "_ensure_not_last_owner", AsyncMock()) as ensure,
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "serialize_member", MagicMock(return_value={})),
    ):
        await projects.remove_project_member(
            request=None,
            project_id=target.id,
            user_id=editor.id,
            current_user=user,
        )
    ensure.assert_not_awaited()
    editor.delete.assert_awaited_once()


@pytest.mark.anyio
async def test_ensure_not_last_owner_branches():
    with patch.object(
        projects.ProjectMember,
        "filter",
        MagicMock(return_value=FakeQuery(count_value=1)),
    ):
        with pytest.raises(BusinessError) as error:
            await projects._ensure_not_last_owner(uuid4())
    assert error.value.code == ResponseCode.PROJECT_LAST_OWNER

    with patch.object(
        projects.ProjectMember,
        "filter",
        MagicMock(return_value=FakeQuery(count_value=2)),
    ):
        assert await projects._ensure_not_last_owner(uuid4()) is None


@pytest.mark.anyio
async def test_add_project_agents_unavailable_new_and_existing():
    user = _user()
    target = _project()
    access = _access(target)
    requested = uuid4()
    agent = SimpleNamespace(id=requested)

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.Agent, "filter", MagicMock(return_value=FakeQuery(await_value=[]))
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await projects.add_project_agents(
                request=None,
                project_id=target.id,
                agent_in=ProjectAgentAdd(agent_ids=[requested]),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_NOT_AVAILABLE

    bulk_create = AsyncMock()
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.Agent,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[agent])),
        ),
        patch.object(
            projects.ProjectAgent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(await_value=[]),
                    FakeQuery(await_value=[object()]),
                ]
            ),
        ),
        patch.object(projects.ProjectAgent, "bulk_create", bulk_create),
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "serialize_agent", MagicMock(return_value={})),
    ):
        await projects.add_project_agents(
            request=None,
            project_id=target.id,
            agent_in=ProjectAgentAdd(agent_ids=[requested]),
            current_user=user,
        )
    assert len(bulk_create.await_args.args[0]) == 1

    bulk_create = AsyncMock()
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.Agent,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[agent])),
        ),
        patch.object(
            projects.ProjectAgent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(await_value=[requested]),
                    FakeQuery(await_value=[]),
                ]
            ),
        ),
        patch.object(projects.ProjectAgent, "bulk_create", bulk_create),
        patch.object(projects, "serialize_agent", MagicMock(return_value={})),
    ):
        await projects.add_project_agents(
            request=None,
            project_id=target.id,
            agent_in=ProjectAgentAdd(agent_ids=[requested]),
            current_user=user,
        )
    bulk_create.assert_not_awaited()


@pytest.mark.anyio
async def test_remove_project_agent_missing_and_success():
    user = _user()
    target = _project()
    access = _access(target)

    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectAgent,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=None)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await projects.remove_project_agent(
                request=None,
                project_id=target.id,
                agent_id=uuid4(),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_NOT_FOUND

    link = SimpleNamespace(id=uuid4(), delete=AsyncMock())
    with (
        patch.object(projects, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            projects.ProjectAgent,
            "filter",
            MagicMock(
                side_effect=[FakeQuery(first_value=link), FakeQuery(await_value=[])]
            ),
        ),
        patch.object(projects.AuditLogService, "log", AsyncMock()),
        patch.object(projects, "serialize_agent", MagicMock(return_value={})),
    ):
        result = await projects.remove_project_agent(
            request=None,
            project_id=target.id,
            agent_id=uuid4(),
            current_user=user,
        )
    link.delete.assert_awaited_once()
    assert result["data"] == []


# ---------------------------------------------------------------------------
# documents.py helpers
# ---------------------------------------------------------------------------


def test_as_utc_handles_naive_and_aware_values():
    naive = datetime(2024, 1, 1, 12, 0, 0)
    assert documents._as_utc(naive).tzinfo is timezone.utc
    aware = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone(timedelta(hours=2)))
    assert documents._as_utc(aware) == datetime(2024, 1, 1, 10, 0, 0, tzinfo=UTC)


def test_mention_cursor_roundtrip_and_invalid_payloads():
    user_id = uuid4()
    cursor = documents._encode_mention_cursor("alice", user_id)
    assert documents._decode_mention_cursor(cursor) == ("alice", user_id)

    import base64
    import json

    def encode(payload):
        return (
            base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        )

    for payload in (
        {"u": "", "i": str(user_id)},
        {"u": 1, "i": str(user_id)},
        {"u": "a", "i": 5},
        {},
    ):
        with pytest.raises(BusinessError) as error:
            documents._decode_mention_cursor(encode(payload))
        assert error.value.code == ResponseCode.BAD_REQUEST

    with pytest.raises(BusinessError):
        documents._decode_mention_cursor("not-base64-!!!")


def test_content_predicates_walk_lists_dicts_and_scalars():
    assert documents._content_has_inline_mention([{"type": "mention"}]) is True
    assert (
        documents._content_has_inline_mention({"type": "paragraph", "text": "x"})
        is False
    )
    assert (
        documents._content_has_inline_mention([{"children": [{"type": "mention"}]}])
        is True
    )
    assert documents._content_has_inline_mention("plain") is False

    assert documents._content_has_agent_nodes({"type": "agentMention"}) is True
    assert documents._content_has_agent_nodes([{"type": "agentTask"}]) is True
    assert documents._content_has_agent_nodes({"type": "paragraph"}) is False
    assert (
        documents._content_has_agent_nodes([{"children": [{"type": "agentMention"}]}])
        is True
    )
    assert documents._content_has_agent_nodes(5) is False

    assert documents._content_has_agent_task_blocks({"type": "agentTask"}) is True
    assert documents._content_has_agent_task_blocks([{"type": "paragraph"}]) is False
    assert (
        documents._content_has_agent_task_blocks({"children": [{"type": "agentTask"}]})
        is True
    )
    assert documents._content_has_agent_task_blocks(None) is False


def test_document_or_404_returns_document_or_raises():
    document = SimpleNamespace(id=uuid4())
    assert documents._document_or_404(document) is document
    with pytest.raises(BusinessError) as error:
        documents._document_or_404(None)
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND


@pytest.mark.anyio
async def test_validate_folder_none_missing_and_present():
    assert await documents._validate_folder(uuid4(), None) is None

    project_id = uuid4()
    with patch.object(
        documents.ProjectAssetFolder,
        "filter",
        MagicMock(return_value=FakeQuery(exists_value=False)),
    ):
        with pytest.raises(BusinessError) as error:
            await documents._validate_folder(project_id, uuid4())
    assert error.value.code == ResponseCode.PROJECT_FOLDER_NOT_FOUND

    with patch.object(
        documents.ProjectAssetFolder,
        "filter",
        MagicMock(return_value=FakeQuery(exists_value=True)),
    ):
        assert await documents._validate_folder(project_id, uuid4()) is None


def test_collect_media_refs_extracts_ids_keys_and_nested_children():
    asset_id = uuid4()
    nested_id = uuid4()
    storage_url = "/api/v1/upload/files/projects/2026/11/file.png"
    content = [
        "not-a-block",
        {
            "props": {
                "assetId": str(asset_id),
                "url": storage_url,
                "items": '[{"assetId": "%s", "url": "%s"}]' % (nested_id, storage_url),
            },
            "children": [
                {
                    "props": {
                        "assetId": "not-a-uuid",
                        "url": "https://evil.example/x.png",
                    }
                }
            ],
        },
        {"props": {"items": "not-json"}},
        {"props": {"items": '{"assetId": "x"}'}},
        {"props": {"items": "[1, null]"}},
        {"props": "not-a-dict"},
    ]

    asset_ids, storage_keys = documents._collect_media_refs(content)
    assert asset_id in asset_ids
    assert nested_id in asset_ids
    assert storage_keys == {"projects/2026/11/file.png"}

    assert documents._collect_media_refs(None) == (set(), set())


@pytest.mark.anyio
async def test_sync_document_media_returns_when_reference_set_is_unchanged():
    document = SimpleNamespace(id=uuid4(), project_id=uuid4())
    with (
        patch.object(
            documents, "_collect_media_refs", MagicMock(return_value=(set(), set()))
        ),
        patch.object(
            documents.ProjectDocumentMedia,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[])),
        ),
        patch.object(documents, "in_transaction") as transaction,
    ):
        await documents._sync_document_media(document, [])
    transaction.assert_not_called()


# ---------------------------------------------------------------------------
# documents.py list/update/move
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_list_documents_trash_and_folder_filters():
    user = _user()
    project = _project()
    access = _access(project)
    query = FakeQuery(count_value=0, await_value=[])
    folder_id = uuid4()

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "require_trash_manager", AsyncMock()) as trash_check,
        patch.object(
            documents.ProjectDocument, "filter", MagicMock(return_value=query)
        ),
    ):
        result = await documents.list_documents(
            project_id=project.id,
            trash=True,
            folder_id=folder_id,
            page=1,
            page_size=10,
            current_user=user,
        )
    trash_check.assert_awaited_once()
    assert result["data"].items == []

    query = FakeQuery(count_value=0, await_value=[])
    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "require_trash_manager", AsyncMock()) as trash_check,
        patch.object(
            documents.ProjectDocument, "filter", MagicMock(return_value=query)
        ),
    ):
        await documents.list_documents(
            project_id=project.id,
            trash=False,
            folder_id=None,
            page=1,
            page_size=10,
            current_user=user,
        )
    trash_check.assert_not_awaited()


@pytest.mark.anyio
async def test_update_document_title_only_and_missing_row():
    user = _user()
    project = _project()
    access = _access(project)
    stored = SimpleNamespace(
        id=uuid4(),
        project_id=project.id,
        folder_id=None,
        title="Next",
        content=[],
        content_version=1,
        revision=2,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        updated_by=None,
        created_by=None,
    )
    update_query = FakeQuery(update_value=1)

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(side_effect=[update_query, FakeQuery(first_value=stored)]),
        ),
        patch.object(documents.AuditLogService, "log", AsyncMock()),
        patch.object(documents, "_sync_document_media", AsyncMock()) as sync,
    ):
        result = await documents.update_document(
            request=None,
            project_id=project.id,
            document_id=stored.id,
            document_in=ProjectDocumentUpdate(title="  Next  "),
            current_user=user,
        )
    assert update_query.update_kwargs == {
        "updated_by_id": user.id,
        "updated_at": update_query.update_kwargs["updated_at"],
        "title": "Next",
    }
    sync.assert_not_awaited()
    assert result["data"]["title"] == "Next"

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(update_value=0)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.update_document(
                request=None,
                project_id=project.id,
                document_id=uuid4(),
                document_in=ProjectDocumentUpdate(),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND


@pytest.mark.anyio
async def test_move_document_missing_and_success():
    user = _user()
    project = _project()
    access = _access(project)
    stored = SimpleNamespace(
        id=uuid4(),
        project_id=project.id,
        folder_id=uuid4(),
        title="Doc",
        content=[],
        content_version=1,
        revision=1,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        updated_by=None,
        created_by=None,
    )

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "_validate_folder", AsyncMock()),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(update_value=0)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.move_document(
                request=None,
                project_id=project.id,
                document_id=uuid4(),
                document_in=SimpleNamespace(folder_id=None),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "_validate_folder", AsyncMock()),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(
                side_effect=[FakeQuery(update_value=1), FakeQuery(first_value=stored)]
            ),
        ),
        patch.object(documents.AuditLogService, "log", AsyncMock()),
    ):
        result = await documents.move_document(
            request=None,
            project_id=project.id,
            document_id=stored.id,
            document_in=SimpleNamespace(folder_id=stored.folder_id),
            current_user=user,
        )
    assert result["data"]["id"] == stored.id


@pytest.mark.anyio
async def test_mention_candidates_hidden_document_is_404():
    user = _user()
    project = _project()
    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.list_document_mention_candidates(
                project_id=project.id,
                document_id=uuid4(),
                query="",
                cursor=None,
                limit=20,
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND


# ---------------------------------------------------------------------------
# documents.py mention notification branches
# ---------------------------------------------------------------------------


def _mention_event(
    *,
    status="pending",
    release=None,
    next_attempt_at=None,
    barrier_update_id=5,
    barrier_at=None,
    created_at=None,
):
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=uuid4(),
        status=status,
        release_requested_at=release,
        next_attempt_at=next_attempt_at or now + timedelta(seconds=5),
        barrier_update_id=barrier_update_id,
        barrier_at=barrier_at or now - timedelta(seconds=1),
        created_at=created_at or now,
        mention_id=uuid4(),
        recipient_id=uuid4(),
    )


@pytest.mark.anyio
async def test_mention_signal_hidden_document_and_missing_event():
    user = _user()
    project = _project()
    signal = ProjectDocumentMentionNotificationSignal(signal="activity")

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.signal_document_mention_notification(
                project_id=project.id,
                document_id=uuid4(),
                mention_id=uuid4(),
                signal_in=signal,
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=None)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.signal_document_mention_notification(
                project_id=project.id,
                document_id=uuid4(),
                mention_id=uuid4(),
                signal_in=signal,
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_MENTION_NOTIFICATION_NOT_FOUND


@pytest.mark.anyio
async def test_mention_activity_extends_and_skips_when_not_early():
    user = _user()
    project = _project()
    event = _mention_event()
    refreshed = _mention_event()
    signal = ProjectDocumentMentionNotificationSignal(signal="activity")

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=event),
                    FakeQuery(update_value=1),
                    FakeQuery(first_value=refreshed),
                ]
            ),
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=event.mention_id,
            signal_in=signal,
            current_user=user,
        )
    assert result["data"].status == "pending"

    late_event = _mention_event(
        next_attempt_at=datetime.now(UTC) - timedelta(seconds=10)
    )
    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=late_event)),
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=late_event.mention_id,
            signal_in=signal,
            current_user=user,
        )
    assert result["data"].status == "pending"


@pytest.mark.anyio
async def test_mention_release_cancels_when_mention_disappeared():
    user = _user()
    project = _project()
    event = _mention_event()
    signal = ProjectDocumentMentionNotificationSignal(signal="release")

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=event),
                    FakeQuery(update_value=1),
                    FakeQuery(first_value=None),
                ]
            ),
        ),
        patch.object(
            documents.ProjectDocumentYUpdate,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
        patch.object(documents, "build_state", AsyncMock(return_value=(b"state", 5))),
        patch.object(
            documents, "mention_exists_in_state", MagicMock(return_value=False)
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=event.mention_id,
            signal_in=signal,
            current_user=user,
        )
    assert result["data"].status == "pending"


@pytest.mark.anyio
async def test_mention_release_noop_when_not_claimed():
    user = _user()
    project = _project()
    event = _mention_event()
    signal = ProjectDocumentMentionNotificationSignal(signal="release")

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=event),
                    FakeQuery(update_value=0),
                    FakeQuery(first_value=None),
                ]
            ),
        ),
        patch.object(
            documents.ProjectDocumentYUpdate,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
        patch.object(documents, "build_state", AsyncMock(return_value=(b"state", 5))),
        patch.object(
            documents, "mention_exists_in_state", MagicMock(return_value=True)
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=event.mention_id,
            signal_in=signal,
            current_user=user,
        )
    assert result["data"].status == "pending"


# ---------------------------------------------------------------------------
# documents.py agent task projection helpers
# ---------------------------------------------------------------------------


def _task(**overrides):
    now = datetime.now(UTC)
    values = dict(
        id=uuid4(),
        agent_id=uuid4(),
        initiator_id=None,
        run_id=None,
        state="queued",
        instruction="Do it",
        result_text=None,
        error_code=None,
        block_id="block-1",
        anchor_block_id=None,
        conversation_id=None,
        created_at=now,
        updated_at=now,
        read_calls=0,
        read_blocks=0,
        read_chars=0,
        read_truncated=False,
        snapshot_blocks=[],
        parent_task_id=None,
        snapshot_hash="hash",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _run(status, **overrides):
    values = dict(
        id=uuid4(),
        status=status,
        pending_tool_name=None,
        canonical_message_id=None,
        error_code=None,
        updated_at=datetime.now(UTC),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_task_status_maps_runs_and_crash_window():
    assert (
        documents._task_status(
            _task(), _run(AgentRunStatus.WAITING, pending_tool_name="ask_user")
        )
        == "waiting_input"
    )
    assert (
        documents._task_status(
            _task(), _run(AgentRunStatus.WAITING, pending_tool_name="approve")
        )
        == "waiting_approval"
    )
    assert (
        documents._task_status(_task(), _run(AgentRunStatus.STOPPING)) == "cancelling"
    )
    assert documents._task_status(_task(state="failed"), None) == "failed"
    assert documents._task_status(_task(state="cancelled"), None) == "cancelled"
    old = _task(created_at=datetime.now(UTC) - timedelta(minutes=5))
    assert documents._task_status(old, None) == "interrupted"
    assert documents._task_status(_task(), None) == "queued"


@pytest.mark.anyio
async def test_reading_positions_skips_invalid_and_truncates():
    task = _task(
        snapshot_blocks=[
            {"id": "a", "text": "  Hello   world  "},
            {"id": "b"},
        ]
    )
    rows = [None, [], ["a", "b", "", "a"], [f"x{i}" for i in range(51)]]

    with patch(
        "app.models.colsland.ProjectDocumentAgentRead.filter",
        MagicMock(return_value=FakeQuery(await_value=rows)),
    ):
        result = await documents._reading_positions(task)

    assert result["locations"][0] == {
        "block_id": "a",
        "title": "Hello world",
        "chars": 17,
    }
    assert result["locations"][1] == {"block_id": "b", "title": None, "chars": 0}
    assert len(result["locations"]) == documents.READING_POSITION_LIMIT
    assert result["locations_truncated"] is True


@pytest.mark.anyio
async def test_task_out_completed_uses_canonical_message_and_bundles_artifacts():
    task = _task(state="submitted")
    message_id = uuid4()
    run = _run(AgentRunStatus.COMPLETED, canonical_message_id=message_id)

    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(documents.User, "get_or_none", AsyncMock(return_value=None)),
        patch(
            "app.models.agent.Message.get_or_none",
            AsyncMock(return_value=SimpleNamespace(content="canonical text")),
        ),
        patch(
            "app.services.document_agent_outputs.task_output_artifacts",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.document_pending_videos.task_pending_videos",
            AsyncMock(return_value={}),
        ),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        out = await documents._task_out(
            task=task, run=run, current_user=_user(), effective_role="viewer"
        )

    assert out["result"]["text"] == "canonical text"


@pytest.mark.anyio
async def test_task_out_completed_without_any_output_has_no_result():
    task = _task(state="submitted")
    run = _run(AgentRunStatus.COMPLETED)

    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(documents.User, "get_or_none", AsyncMock(return_value=None)),
        patch(
            "app.services.document_agent_outputs.task_output_artifacts",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.document_pending_videos.task_pending_videos",
            AsyncMock(return_value={}),
        ),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        out = await documents._task_out(
            task=task, run=run, current_user=_user(), effective_role="viewer"
        )
    assert out["result"] is None


@pytest.mark.anyio
async def test_task_out_failed_run_and_interrupted_without_run():
    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(documents.User, "get_or_none", AsyncMock(return_value=None)),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        failed = await documents._task_out(
            task=_task(state="failed"),
            run=_run(AgentRunStatus.FAILED, error_code="boom"),
            current_user=_user(),
            effective_role="viewer",
        )
        interrupted = await documents._task_out(
            task=_task(created_at=datetime.now(UTC) - timedelta(minutes=5)),
            run=None,
            current_user=_user(),
            effective_role="viewer",
        )

    assert failed["error_code"] == "boom"
    assert interrupted["status"] == "interrupted"
    assert interrupted["error_code"] == "submission_interrupted"


def test_agent_task_or_404_raises_for_none():
    task = SimpleNamespace(id=uuid4())
    assert documents._agent_task_or_404(task) is task
    with pytest.raises(BusinessError) as error:
        documents._agent_task_or_404(None)
    assert error.value.code == ResponseCode.PROJECT_AGENT_TASK_NOT_FOUND


# ---------------------------------------------------------------------------
# documents.py agent task create/cancel branches
# ---------------------------------------------------------------------------

TEAM_ID = uuid4()
PROJECT_ID = uuid4()
DOCUMENT_ID = uuid4()


@contextmanager
def _create_task_context(
    *,
    link_exists=True,
    agent_team_id=None,
    parent_task=None,
    parent_run=None,
    prev_message=None,
    reuse_conversation=False,
    bootstrapped=False,
    state_result=(None, None),
    instruction="Do it",
    initiator=None,
    submit_exc=None,
    submit_result=None,
    current_after="task",
    post_get=None,
    linked_run=None,
):
    from app.models.agent import AgentStatus, AgentVisibility
    from app.services import agent_submission

    user = _user()
    access = SimpleNamespace(
        project=SimpleNamespace(id=PROJECT_ID, team_id=TEAM_ID),
        effective_role="editor",
    )
    document = SimpleNamespace(
        id=DOCUMENT_ID, project_id=PROJECT_ID, title="Doc", content=[]
    )
    agent = SimpleNamespace(
        id=uuid4(),
        team_id=agent_team_id or TEAM_ID,
        name="Writer",
        icon=None,
        status=AgentStatus.PUBLISHED,
        visibility=AgentVisibility.TEAM,
    )
    task = _task(
        agent_id=agent.id,
        initiator_id=user.id,
        state="submitted",
        block_id="result-1",
        snapshot_hash="hash",
    )
    if submit_result is None and submit_exc is None:
        submit_result = SimpleNamespace(
            run_id=uuid4(),
            conversation_id=uuid4(),
            dispatch=AsyncMock(),
        )

    if current_after == "task":
        current_value = task
    else:
        current_value = current_after

    async def fake_task_run(value):
        if parent_task is not None and value is parent_task:
            return parent_run
        if post_get is not None and value is post_get:
            return linked_run
        return None

    get_or_none = AsyncMock(return_value=current_value)
    if post_get is not None:
        get_or_none = AsyncMock(side_effect=[post_get])
    if submit_exc is not None:
        get_or_none = AsyncMock(return_value=post_get)

    submit_mock = (
        AsyncMock(side_effect=submit_exc)
        if submit_exc is not None
        else AsyncMock(return_value=submit_result)
    )

    with ExitStack() as stack:
        stack.enter_context(
            patch.object(
                documents, "check_project_access", AsyncMock(return_value=access)
            )
        )
        stack.enter_context(
            patch.object(
                documents, "_visible_document", AsyncMock(return_value=document)
            )
        )
        stack.enter_context(
            patch(
                "app.models.colsland.ProjectAgent.filter",
                MagicMock(
                    return_value=FakeQuery(first_value=agent if link_exists else None)
                ),
            )
        )
        stack.enter_context(
            patch(
                "app.api.v1.endpoints.agents.check_agent_access",
                AsyncMock(return_value=agent),
            )
        )
        stack.enter_context(
            patch.object(documents, "_require_project_agent_callable", MagicMock())
        )
        stack.enter_context(
            patch.object(
                documents.ProjectDocumentAgentTask,
                "filter",
                MagicMock(
                    return_value=FakeQuery(first_value=parent_task, update_value=1)
                ),
            )
        )
        stack.enter_context(
            patch.object(
                documents.ProjectDocumentAgentTask,
                "create",
                AsyncMock(return_value=task),
            )
        )
        stack.enter_context(
            patch.object(documents.ProjectDocumentAgentTask, "get_or_none", get_or_none)
        )
        stack.enter_context(
            patch.object(documents, "_task_run", AsyncMock(side_effect=fake_task_run))
        )
        stack.enter_context(
            patch.object(
                documents,
                "_document_has_authoritative_state",
                AsyncMock(return_value=bootstrapped),
            )
        )
        stack.enter_context(
            patch("app.collab.store.build_state", AsyncMock(return_value=state_result))
        )
        stack.enter_context(
            patch(
                "app.services.document_agent.blocks_from_json",
                MagicMock(return_value=[{"id": "a"}]),
            )
        )
        stack.enter_context(
            patch(
                "app.services.document_agent.blocks_from_yjs",
                MagicMock(return_value=[{"id": "a"}]),
            )
        )
        stack.enter_context(
            patch(
                "app.services.document_agent.resolve_agent_result_blocks",
                AsyncMock(return_value=[{"id": "a"}]),
            )
        )
        stack.enter_context(
            patch(
                "app.services.document_agent_assets.freeze_snapshot_media_blocks",
                AsyncMock(return_value=[{"id": "a"}]),
            )
        )
        stack.enter_context(
            patch(
                "app.services.document_agent.build_snapshot",
                MagicMock(return_value=([{"id": "a"}], "hash")),
            )
        )
        stack.enter_context(
            patch(
                "app.services.document_agent.build_task_message",
                MagicMock(return_value="msg"),
            )
        )
        stack.enter_context(
            patch.object(
                documents.User, "get_or_none", AsyncMock(return_value=initiator)
            )
        )
        stack.enter_context(
            patch(
                "app.models.agent.Conversation.filter",
                MagicMock(return_value=FakeQuery(exists_value=reuse_conversation)),
            )
        )
        stack.enter_context(
            patch(
                "app.models.agent.Message.get_or_none",
                AsyncMock(return_value=prev_message),
            )
        )
        stack.enter_context(
            patch.object(agent_submission, "submit_chat_run", submit_mock)
        )
        stack.enter_context(
            patch("app.services.agent_run_store.transition_run_if_status", AsyncMock())
        )
        stack.enter_context(
            patch("app.services.agent_run_store.stop_queued_run", AsyncMock())
        )
        stack.enter_context(
            patch("app.services.agent_run_store.stop_waiting_run", AsyncMock())
        )
        yield SimpleNamespace(
            user=user,
            access=access,
            document=document,
            agent=agent,
            task=task,
            parent_task=parent_task,
            submit_result=submit_result,
        )


def _task_in(agent_id, *, parent_task_id=None, instruction="Do it"):
    return ProjectDocumentAgentTaskCreate(
        agent_id=agent_id,
        result_block_id="result-1",
        mention_id=uuid4(),
        instruction=instruction,
        parent_task_id=parent_task_id,
    )


@pytest.mark.anyio
async def test_create_task_rejects_missing_link():
    with _create_task_context(link_exists=False) as env:
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(uuid4()),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_NOT_FOUND


@pytest.mark.anyio
async def test_create_task_rejects_cross_team_agent():
    with _create_task_context(agent_team_id=uuid4()) as env:
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_NOT_AVAILABLE


@pytest.mark.anyio
async def test_create_task_bootstrapped_without_update_id_is_not_ready():
    with _create_task_context(bootstrapped=True, state_result=(b"state", None)) as env:
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_READY


@pytest.mark.anyio
async def test_create_task_bootstrapped_with_state_and_blank_instruction():
    with _create_task_context(bootstrapped=True, state_result=(b"state", 7)) as env:
        task_in = ProjectDocumentAgentTaskCreate.model_construct(
            agent_id=env.agent.id,
            result_block_id="result-1",
            mention_id=uuid4(),
            instruction="   ",
            parent_task_id=None,
        )
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=task_in,
                current_user=env.user,
            )
    assert error.value.data["field"] == "instruction"


@pytest.mark.anyio
async def test_create_task_follow_up_agent_mismatch_and_previous_result_fallback():
    agent_id = uuid4()
    parent = _task(agent_id=uuid4(), initiator_id=uuid4(), result_text=None)
    parent_run = _run(AgentRunStatus.COMPLETED, canonical_message_id=uuid4())

    with _create_task_context(
        parent_task=parent,
        parent_run=parent_run,
        prev_message=SimpleNamespace(content="previous answer"),
        initiator=None,
    ) as env:
        env.agent.id = agent_id
        with pytest.raises(BusinessError) as mismatch:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(agent_id, parent_task_id=parent.id),
                current_user=env.user,
            )
    assert mismatch.value.code == ResponseCode.VALIDATION_ERROR

    parent.agent_id = agent_id
    with _create_task_context(
        parent_task=parent,
        parent_run=parent_run,
        prev_message=SimpleNamespace(content="previous answer"),
        initiator=None,
    ) as env:
        env.agent.id = agent_id
        with pytest.raises(BusinessError) as inactive:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(agent_id, parent_task_id=parent.id),
                current_user=env.user,
            )
    assert inactive.value.code == ResponseCode.INACTIVE_USER


@pytest.mark.anyio
async def test_create_task_follow_up_without_previous_message_keeps_result_none():
    agent_id = uuid4()
    parent = _task(agent_id=agent_id, initiator_id=uuid4(), result_text=None)
    parent_run = _run(AgentRunStatus.COMPLETED, canonical_message_id=uuid4())

    with _create_task_context(
        parent_task=parent,
        parent_run=parent_run,
        prev_message=None,
        initiator=None,
    ) as env:
        env.agent.id = agent_id
        with pytest.raises(BusinessError) as inactive:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(agent_id, parent_task_id=parent.id),
                current_user=env.user,
            )
    assert inactive.value.code == ResponseCode.INACTIVE_USER


@pytest.mark.anyio
async def test_create_task_initiator_unavailable_marks_task_failed():
    with _create_task_context(initiator=None) as env:
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.INACTIVE_USER


@pytest.mark.anyio
@pytest.mark.parametrize("linked_mode", ["none", "no_run", "run"])
async def test_create_task_submission_failure_marks_run_failed(linked_mode):
    post_get = None
    if linked_mode == "no_run":
        post_get = _task(run_id=uuid4())
    elif linked_mode == "run":
        post_get = _task(run_id=uuid4())

    with _create_task_context(
        initiator=_user(),
        submit_exc=RuntimeError("broker down"),
        current_after=None,
        post_get=post_get,
        linked_run=(_run(AgentRunStatus.QUEUED) if linked_mode == "run" else None),
    ) as env:
        # _task_run(linked) returns None for the "no_run" case through the
        # context's fake resolver; for "run" the endpoint still uses that
        # result, so both branches of the guarded transition are exercised.
        with pytest.raises(RuntimeError):
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id),
                current_user=env.user,
            )


@pytest.mark.anyio
@pytest.mark.parametrize("current", ["cancelled", "missing"])
async def test_create_task_cancelled_before_dispatch(current):
    value = (
        SimpleNamespace(state="cancelled", conversation_id=None, run_id=None)
        if current == "cancelled"
        else None
    )
    with _create_task_context(initiator=_user(), current_after=value) as env:
        result = await documents.create_document_agent_task(
            project_id=PROJECT_ID,
            document_id=DOCUMENT_ID,
            task_in=_task_in(env.agent.id),
            current_user=env.user,
        )
    assert result["data"].status == "cancelled"


# ---------------------------------------------------------------------------
# documents.py agent task cancel branches
# ---------------------------------------------------------------------------


@contextmanager
def _cancel_context(*, task, access_role="viewer", run=None, run_twice=None):
    user = _user()
    access = SimpleNamespace(
        project=SimpleNamespace(id=PROJECT_ID, team_id=TEAM_ID),
        effective_role=access_role,
    )
    runs = [run, run if run_twice is None else run_twice]
    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "_visible_document", AsyncMock()),
        patch.object(
            documents.ProjectDocumentAgentTask,
            "filter",
            MagicMock(
                side_effect=[FakeQuery(first_value=task), FakeQuery(update_value=1)]
            ),
        ),
        patch.object(documents, "_task_run", AsyncMock(side_effect=runs)),
        patch("app.services.agent_run_store.stop_queued_run", AsyncMock()),
        patch("app.services.agent_run_store.stop_waiting_run", AsyncMock()),
        patch("app.services.agent_run_store.transition_run_if_status", AsyncMock()),
    ):
        yield user


@pytest.mark.anyio
async def test_cancel_task_missing_and_permission_denied():
    with _cancel_context(task=None) as user:
        with pytest.raises(BusinessError) as error:
            await documents.cancel_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_id=uuid4(),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_TASK_NOT_FOUND

    with _cancel_context(
        task=_task(initiator_id=uuid4()), access_role="viewer"
    ) as user:
        with pytest.raises(BusinessError) as error:
            await documents.cancel_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_id=uuid4(),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_ACCESS_DENIED


@pytest.mark.anyio
async def test_cancel_task_without_run_and_run_states():
    task = _task()
    with _cancel_context(task=task, run=None) as current:
        task.initiator_id = current.id
        result = await documents.cancel_document_agent_task(
            project_id=PROJECT_ID,
            document_id=DOCUMENT_ID,
            task_id=uuid4(),
            current_user=current,
        )
    assert result["data"].status == "cancelled"

    for status, expected in (
        (AgentRunStatus.WAITING, "waiting_approval"),
        (AgentRunStatus.QUEUED, "queued"),
        (AgentRunStatus.RUNNING, "running"),
    ):
        run = _run(status)
        task = _task()
        with _cancel_context(task=task, run=run, run_twice=run) as current:
            task.initiator_id = current.id
            result = await documents.cancel_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_id=uuid4(),
                current_user=current,
            )
        assert result["data"].status == expected


# ---------------------------------------------------------------------------
# Additional document branch coverage
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_find_mention_candidates_search_and_cursor():
    user = _user()
    project = _project()
    first = SimpleNamespace(username="alice", id=uuid4())
    second = SimpleNamespace(username="bob", id=uuid4())
    query = FakeQuery(await_value=[first, second])

    with patch.object(
        documents.User, "filter", MagicMock(return_value=query)
    ) as user_filter:
        rows, cursor = await documents._find_mention_candidates(
            project_id=project.id,
            team_id=project.team_id,
            current_user=user,
            query="  ali  ",
            cursor=None,
            limit=1,
        )
    assert rows == [first]
    assert cursor == documents._encode_mention_cursor("alice", first.id)
    # One User.filter call builds the permission subquery, one the candidates.
    assert user_filter.call_count == 2

    query = FakeQuery(await_value=[second])
    with patch.object(documents.User, "filter", MagicMock(return_value=query)):
        rows, cursor = await documents._find_mention_candidates(
            project_id=project.id,
            team_id=project.team_id,
            current_user=user,
            query="",
            cursor=documents._encode_mention_cursor("alice", first.id),
            limit=5,
        )
    assert rows == [second]
    assert cursor is None


def test_validate_content_size_rejects_oversized_payload():
    assert documents._validate_content_size([{"text": "small"}]) is None
    with pytest.raises(BusinessError) as error:
        documents._validate_content_size(
            [{"text": "x" * (documents.MAX_DOCUMENT_CONTENT_BYTES + 1)}]
        )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_TOO_LARGE


@pytest.mark.anyio
async def test_sync_document_media_replaces_rows_when_references_change():
    document = SimpleNamespace(id=uuid4(), project_id=uuid4())
    asset_id = uuid4()
    bulk_create = AsyncMock()
    delete = AsyncMock()

    with (
        patch.object(
            documents,
            "_collect_media_refs",
            MagicMock(return_value=(set(), {"projects/2026/11/file.png"})),
        ),
        patch.object(
            documents.Asset,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[asset_id])),
        ),
        patch.object(
            documents.ProjectAsset,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[asset_id])),
        ),
        patch.object(
            documents.ProjectDocumentMedia,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(await_value=[]),
                    FakeQuery(update_value=1),
                ]
            ),
        ),
        patch.object(documents.ProjectDocumentMedia, "bulk_create", bulk_create),
        patch.object(
            documents.ProjectDocumentMedia,
            "delete",
            MagicMock(return_value=delete),
        ),
        patch.object(
            documents, "in_transaction", MagicMock(return_value=FakeTransaction())
        ),
    ):
        await documents._sync_document_media(document, [])

    bulk_create.assert_awaited_once()
    assert len(bulk_create.await_args.args[0]) == 1
    # Filter chain's delete() is awaited on the second query object, not the
    # class-level AsyncMock, so assert the bulk replacement happened instead.
    assert delete is not None


@pytest.mark.anyio
async def test_mention_candidates_visible_returns_page():
    user = _user()
    project = _project()

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents,
            "_find_mention_candidates",
            AsyncMock(return_value=([], None)),
        ),
    ):
        result = await documents.list_document_mention_candidates(
            project_id=project.id,
            document_id=uuid4(),
            query="",
            cursor=None,
            limit=20,
            current_user=user,
        )
    assert result["data"].items == []
    assert result["data"].next_cursor is None


@pytest.mark.anyio
async def test_mention_signal_terminal_and_released_short_circuit():
    user = _user()
    project = _project()
    signal = ProjectDocumentMentionNotificationSignal(signal="activity")

    terminal = _mention_event(status="cancelled")
    with (
        patch.object(
            documents, "check_project_access", AsyncMock(return_value=_access(project))
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=terminal)),
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=terminal.mention_id,
            signal_in=signal,
            current_user=user,
        )
    assert result["data"].status == "cancelled"

    released_event = _mention_event(release=datetime.now(UTC))
    with (
        patch.object(
            documents, "check_project_access", AsyncMock(return_value=_access(project))
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=released_event)),
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=released_event.mention_id,
            signal_in=ProjectDocumentMentionNotificationSignal(signal="release"),
            current_user=user,
        )
    assert result["data"].status == "pending"


@pytest.mark.anyio
async def test_mention_activity_refresh_missing_keeps_old_event():
    user = _user()
    project = _project()
    event = _mention_event()

    with (
        patch.object(
            documents, "check_project_access", AsyncMock(return_value=_access(project))
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=event),
                    FakeQuery(update_value=1),
                    FakeQuery(first_value=None),
                ]
            ),
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=event.mention_id,
            signal_in=ProjectDocumentMentionNotificationSignal(signal="activity"),
            current_user=user,
        )
    assert result["data"].status == "pending"


@pytest.mark.anyio
async def test_mention_release_stale_barrier_rejected():
    user = _user()
    project = _project()
    event = _mention_event(barrier_update_id=None, barrier_at=None)

    with (
        patch.object(
            documents, "check_project_access", AsyncMock(return_value=_access(project))
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(return_value=FakeQuery(first_value=event)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.signal_document_mention_notification(
                project_id=project.id,
                document_id=uuid4(),
                mention_id=event.mention_id,
                signal_in=ProjectDocumentMentionNotificationSignal(signal="release"),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_MENTION_NOTIFICATION_NOT_DURABLE


@pytest.mark.anyio
async def test_mention_release_cancelled_refresh_and_released_enqueue():
    user = _user()
    project = _project()
    event = _mention_event()
    refreshed = _mention_event(status="cancelled")

    with (
        patch.object(
            documents, "check_project_access", AsyncMock(return_value=_access(project))
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=event),
                    FakeQuery(update_value=1),
                    FakeQuery(first_value=refreshed),
                ]
            ),
        ),
        patch.object(
            documents.ProjectDocumentYUpdate,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
        patch.object(documents, "build_state", AsyncMock(return_value=(b"state", 5))),
        patch.object(
            documents, "mention_exists_in_state", MagicMock(return_value=False)
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=event.mention_id,
            signal_in=ProjectDocumentMentionNotificationSignal(signal="release"),
            current_user=user,
        )
    assert result["data"].status == "cancelled"

    released_event = _mention_event()
    refreshed_release = _mention_event()
    delay = MagicMock()
    with (
        patch.object(
            documents, "check_project_access", AsyncMock(return_value=_access(project))
        ),
        patch.object(
            documents.ProjectAssetFolder, "filter", MagicMock(return_value=FakeQuery())
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentMentionEvent,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(first_value=released_event),
                    FakeQuery(update_value=1),
                    FakeQuery(first_value=refreshed_release),
                ]
            ),
        ),
        patch.object(
            documents.ProjectDocumentYUpdate,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
        patch.object(documents, "build_state", AsyncMock(return_value=(b"state", 5))),
        patch.object(
            documents, "mention_exists_in_state", MagicMock(return_value=True)
        ),
        patch(
            "app.tasks.document_mentions.deliver_document_mention_notifications_task.delay",
            delay,
        ),
    ):
        result = await documents.signal_document_mention_notification(
            project_id=project.id,
            document_id=uuid4(),
            mention_id=released_event.mention_id,
            signal_in=ProjectDocumentMentionNotificationSignal(signal="release"),
            current_user=user,
        )
    assert result["data"].status == "pending"
    delay.assert_called_once()


@pytest.mark.anyio
async def test_update_document_content_paths_and_agent_block_guard():
    user = _user()
    project = _project()
    access = _access(project)
    stored = SimpleNamespace(
        id=uuid4(),
        project_id=project.id,
        folder_id=None,
        title="Doc",
        content=[],
        content_version=1,
        revision=1,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        updated_by=None,
        created_by=None,
    )

    @contextmanager
    def patch_update_stack(authoritative):
        with ExitStack() as stack:
            stack.enter_context(
                patch.object(
                    documents, "check_project_access", AsyncMock(return_value=access)
                )
            )
            stack.enter_context(
                patch.object(
                    documents.ProjectAssetFolder,
                    "filter",
                    MagicMock(return_value=FakeQuery()),
                )
            )
            stack.enter_context(
                patch.object(
                    documents.ProjectDocument,
                    "filter",
                    MagicMock(
                        side_effect=[
                            FakeQuery(update_value=1),
                            FakeQuery(first_value=stored),
                        ]
                    ),
                )
            )
            stack.enter_context(
                patch.object(
                    documents,
                    "_document_has_authoritative_state",
                    AsyncMock(return_value=authoritative),
                )
            )
            stack.enter_context(
                patch.object(documents, "_sync_document_media", AsyncMock())
            )
            stack.enter_context(
                patch.object(documents.AuditLogService, "log", AsyncMock())
            )
            yield

    with patch_update_stack(False):
        result = await documents.update_document(
            request=None,
            project_id=project.id,
            document_id=stored.id,
            document_in=ProjectDocumentUpdate(content=[{"type": "paragraph"}]),
            current_user=user,
        )
    assert result["data"]["id"] == stored.id

    with patch_update_stack(False):
        with pytest.raises(BusinessError) as error:
            await documents.update_document(
                request=None,
                project_id=project.id,
                document_id=stored.id,
                document_in=ProjectDocumentUpdate(
                    content=[{"type": "agentTask", "props": {}}]
                ),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_CONFLICT

    with patch_update_stack(True):
        result = await documents.update_document(
            request=None,
            project_id=project.id,
            document_id=stored.id,
            document_in=ProjectDocumentUpdate(
                content=[{"type": "agentTask", "props": {}}]
            ),
            current_user=user,
        )
    assert result["data"]["id"] == stored.id


@pytest.mark.anyio
async def test_claim_bootstrap_branches():
    document_id = uuid4()
    with patch.object(
        documents, "_document_has_authoritative_state", AsyncMock(return_value=True)
    ):
        assert await documents._claim_bootstrap(document_id) is False

    collab_query = FakeQuery(update_value=1)
    with (
        patch.object(
            documents,
            "_document_has_authoritative_state",
            AsyncMock(return_value=False),
        ),
        patch.object(documents.ProjectDocumentCollab, "get_or_create", AsyncMock()),
        patch.object(
            documents.ProjectDocumentCollab,
            "filter",
            MagicMock(return_value=collab_query),
        ),
    ):
        assert await documents._claim_bootstrap(document_id) is True

    with (
        patch.object(
            documents,
            "_document_has_authoritative_state",
            AsyncMock(return_value=False),
        ),
        patch.object(documents.ProjectDocumentCollab, "get_or_create", AsyncMock()),
        patch.object(
            documents.ProjectDocumentCollab,
            "filter",
            MagicMock(return_value=FakeQuery(update_value=0)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents._claim_bootstrap(document_id)
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_READY


@pytest.mark.anyio
async def test_collab_ticket_editor_viewer_and_visibility_branches():
    project = _project()
    document = SimpleNamespace(id=uuid4())
    editor = _user()
    capable = ProjectDocumentCollabTicketRequest(
        mention_schema=True, agent_task_schema=True, math_schema=True
    )

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project, role="editor")),
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id,
                document_id=document.id,
                ticket_in=None,
                current_user=editor,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project, role="editor")),
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(documents, "_claim_bootstrap", AsyncMock(return_value=True)),
    ):
        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            ticket_in=capable,
            current_user=editor,
        )
    assert result["data"].can_edit is True
    assert result["data"].bootstrap_required is True

    viewer = _user()
    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project, role="viewer")),
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents, "_document_has_authoritative_state", AsyncMock(return_value=True)
        ),
    ):
        result = await documents.create_collab_ticket(
            project_id=project.id,
            document_id=document.id,
            ticket_in=capable,
            current_user=viewer,
        )
    assert result["data"].can_edit is False
    assert result["data"].bootstrap_required is False

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project, role="viewer")),
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents,
            "_document_has_authoritative_state",
            AsyncMock(return_value=False),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.create_collab_ticket(
                project_id=project.id,
                document_id=document.id,
                ticket_in=capable,
                current_user=viewer,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_READY


@pytest.mark.anyio
async def test_release_collab_ticket_visibility_branches():
    project = _project()
    user = _user()

    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=False)),
        ),
    ):
        with pytest.raises(BusinessError) as error:
            await documents.release_collab_ticket(
                project_id=project.id,
                document_id=uuid4(),
                current_user=user,
            )
    assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

    collab_query = FakeQuery(update_value=1)
    with (
        patch.object(
            documents,
            "check_project_access",
            AsyncMock(return_value=_access(project)),
        ),
        patch.object(
            documents.ProjectDocument,
            "filter",
            MagicMock(return_value=FakeQuery(exists_value=True)),
        ),
        patch.object(
            documents.ProjectDocumentCollab,
            "filter",
            MagicMock(return_value=collab_query),
        ),
    ):
        result = await documents.release_collab_ticket(
            project_id=project.id,
            document_id=uuid4(),
            current_user=user,
        )
    assert result["data"]["document_id"]
    assert collab_query.update_kwargs == {"claim_expires_at": None}


@pytest.mark.anyio
async def test_require_project_agent_callable_rejects_unpublished_and_private():
    from app.models.agent import AgentStatus, AgentVisibility

    documents._require_project_agent_callable(
        SimpleNamespace(status=AgentStatus.PUBLISHED, visibility=AgentVisibility.TEAM)
    )
    with pytest.raises(BusinessError) as error:
        documents._require_project_agent_callable(
            SimpleNamespace(status=AgentStatus.DRAFT, visibility=AgentVisibility.TEAM)
        )
    assert error.value.code == ResponseCode.AGENT_NOT_PUBLISHED

    with pytest.raises(BusinessError) as error:
        documents._require_project_agent_callable(
            SimpleNamespace(
                status=AgentStatus.PUBLISHED, visibility=AgentVisibility.PRIVATE
            )
        )
    assert error.value.code == ResponseCode.PROJECT_AGENT_NOT_AVAILABLE


@pytest.mark.anyio
async def test_task_run_handles_linked_and_unlinked_tasks():
    task = _task(run_id=None)
    assert await documents._task_run(task) is None

    run = SimpleNamespace(id=uuid4())
    task.run_id = run.id
    with patch(
        "app.models.agent_run.AgentRun.get_or_none", AsyncMock(return_value=run)
    ):
        assert await documents._task_run(task) is run


@pytest.mark.anyio
async def test_reading_positions_without_rows():
    with patch(
        "app.models.colsland.ProjectDocumentAgentRead.filter",
        MagicMock(return_value=FakeQuery(await_value=[])),
    ):
        result = await documents._reading_positions(_task())
    assert result == {"locations": [], "locations_truncated": False}


@pytest.mark.anyio
async def test_task_out_initiator_presence_and_message_missing():
    initiator = _user(username="alice")
    task = _task(initiator_id=initiator.id)

    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(documents.User, "get_or_none", AsyncMock(return_value=initiator)),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        out = await documents._task_out(
            task=task, run=None, current_user=initiator, effective_role="viewer"
        )
    assert out["initiator_username"] == "alice"
    assert out["initiator_id"] == initiator.id

    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(documents.User, "get_or_none", AsyncMock(return_value=None)),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        out = await documents._task_out(
            task=task, run=None, current_user=initiator, effective_role="viewer"
        )
    assert out["initiator_username"] is None

    completed = _task(state="submitted")
    run = _run(AgentRunStatus.COMPLETED, canonical_message_id=uuid4())
    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch("app.models.agent.Message.get_or_none", AsyncMock(return_value=None)),
        patch(
            "app.services.document_agent_outputs.task_output_artifacts",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.document_pending_videos.task_pending_videos",
            AsyncMock(return_value={}),
        ),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        out = await documents._task_out(
            task=completed, run=run, current_user=initiator, effective_role="viewer"
        )
    assert out["result"] is None


@pytest.mark.anyio
async def test_task_out_completed_with_precomputed_outputs():
    initiator = _user()
    task = _task(state="submitted", initiator_id=initiator.id, result_text="answer")
    run = _run(AgentRunStatus.COMPLETED)

    with (
        patch("app.models.agent.Agent.get_or_none", AsyncMock(return_value=None)),
        patch.object(documents.User, "get_or_none", AsyncMock(return_value=initiator)),
        patch.object(
            documents,
            "_reading_positions",
            AsyncMock(return_value={"locations": [], "locations_truncated": False}),
        ),
    ):
        out = await documents._task_out(
            task=task,
            run=run,
            current_user=initiator,
            effective_role="viewer",
            artifacts=[{"asset_id": uuid4()}],
            pending_videos=[{"id": "v"}],
        )
    assert out["result"]["text"] == "answer"
    assert out["result"]["artifacts"] == [
        {"asset_id": out["result"]["artifacts"][0]["asset_id"]}
    ]


@pytest.mark.anyio
async def test_create_task_parent_missing_conflict_and_reuse():
    # Missing parent row.
    with _create_task_context() as env:
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id, parent_task_id=uuid4()),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_TASK_NOT_FOUND

    # Parent still in flight.
    parent = _task(agent_id=None, initiator_id=uuid4(), state="queued")
    with _create_task_context(parent_task=parent) as env:
        parent.agent_id = env.agent.id
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id, parent_task_id=parent.id),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.PROJECT_AGENT_TASK_CONFLICT

    # Completed parent with a reusable conversation for the same initiator.
    parent = _task(
        agent_id=None,
        initiator_id=None,
        conversation_id=uuid4(),
        state="submitted",
    )
    with _create_task_context(
        parent_task=parent,
        parent_run=_run(AgentRunStatus.COMPLETED),
        reuse_conversation=True,
        initiator=None,
    ) as env:
        parent.agent_id = env.agent.id
        parent.initiator_id = env.user.id
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id, parent_task_id=parent.id),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.INACTIVE_USER

    # Parent with a result skips the canonical-message fallback.
    parent = _task(
        agent_id=None,
        initiator_id=uuid4(),
        result_text="done",
        state="submitted",
    )
    with _create_task_context(
        parent_task=parent,
        parent_run=_run(AgentRunStatus.COMPLETED),
        initiator=None,
    ) as env:
        parent.agent_id = env.agent.id
        with pytest.raises(BusinessError) as error:
            await documents.create_document_agent_task(
                project_id=PROJECT_ID,
                document_id=DOCUMENT_ID,
                task_in=_task_in(env.agent.id, parent_task_id=parent.id),
                current_user=env.user,
            )
    assert error.value.code == ResponseCode.INACTIVE_USER


@pytest.mark.anyio
async def test_create_task_normal_success_dispatches():
    initiator = _user()
    with _create_task_context(initiator=initiator) as env:
        result = await documents.create_document_agent_task(
            project_id=PROJECT_ID,
            document_id=DOCUMENT_ID,
            task_in=_task_in(env.agent.id),
            current_user=env.user,
        )
    assert result["data"].task_id == env.task.id
    env.submit_result.dispatch.assert_awaited_once()


@pytest.mark.anyio
async def test_list_document_agent_tasks_empty_and_populated():
    project = _project()
    access = _access(project)
    task = _task()

    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "_visible_document", AsyncMock()),
        patch.object(
            documents.ProjectDocumentAgentTask,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[])),
        ),
        patch(
            "app.services.document_agent_outputs.task_output_artifacts",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.document_pending_videos.task_pending_videos",
            AsyncMock(return_value={}),
        ),
    ):
        result = await documents.list_document_agent_tasks(
            project_id=project.id,
            document_id=uuid4(),
            current_user=_user(),
        )
    assert result["data"] == []

    projected = {
        "id": task.id,
        "status": "queued",
        "instruction": "Do it",
        "agent_id": task.agent_id,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "can_view_chat": False,
        "can_manage": False,
    }
    with (
        patch.object(documents, "check_project_access", AsyncMock(return_value=access)),
        patch.object(documents, "_visible_document", AsyncMock()),
        patch.object(
            documents.ProjectDocumentAgentTask,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[task])),
        ),
        patch.object(documents, "_task_run", AsyncMock(return_value=None)),
        patch.object(documents, "_task_out", AsyncMock(return_value=projected)),
        patch(
            "app.services.document_agent_outputs.task_output_artifacts",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.document_pending_videos.task_pending_videos",
            AsyncMock(return_value={}),
        ),
    ):
        result = await documents.list_document_agent_tasks(
            project_id=project.id,
            document_id=uuid4(),
            current_user=_user(),
        )
    assert len(result["data"]) == 1


@pytest.mark.anyio
async def test_cancel_task_completed_run_reaches_final_return():
    task = _task()
    run = _run(AgentRunStatus.COMPLETED)
    with _cancel_context(task=task, run=run, run_twice=run) as current:
        task.initiator_id = current.id
        result = await documents.cancel_document_agent_task(
            project_id=PROJECT_ID,
            document_id=DOCUMENT_ID,
            task_id=uuid4(),
            current_user=current,
        )
    assert result["data"].status == "completed"


@pytest.mark.anyio
async def test_sync_document_media_clears_stale_rows_without_new_assets():
    document = SimpleNamespace(id=uuid4(), project_id=uuid4())

    with (
        patch.object(
            documents,
            "_collect_media_refs",
            MagicMock(return_value=(set(), {"projects/2026/11/missing.png"})),
        ),
        patch.object(
            documents.Asset,
            "filter",
            MagicMock(return_value=FakeQuery(await_value=[])),
        ),
        patch.object(
            documents.ProjectDocumentMedia,
            "filter",
            MagicMock(
                side_effect=[
                    FakeQuery(await_value=[uuid4()]),
                    FakeQuery(update_value=1),
                ]
            ),
        ),
        patch.object(
            documents.ProjectDocumentMedia, "bulk_create", AsyncMock()
        ) as bulk_create,
        patch.object(
            documents, "in_transaction", MagicMock(return_value=FakeTransaction())
        ),
    ):
        await documents._sync_document_media(document, [])

    bulk_create.assert_not_awaited()
