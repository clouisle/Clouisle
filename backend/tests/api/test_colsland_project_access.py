from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.api.v1.colsland import access
from app.schemas.response import BusinessError, ResponseCode


class Query:
    def __init__(self, first_value=None):
        self.first_value = first_value

    def __await__(self):
        async def resolve():
            return []

        return resolve().__await__()

    def prefetch_related(self, *_args):
        return self

    def values(self, *_args, **_kwargs):
        return self

    def exclude(self, **_kwargs):
        return self

    async def first(self):
        return self.first_value


def user(*, superuser=False):
    return SimpleNamespace(
        id=uuid4(),
        username="actor",
        email="actor@example.com",
        is_superuser=superuser,
    )


def project():
    return SimpleNamespace(id=uuid4(), team_id=uuid4(), name="Launch")


def membership(role):
    return SimpleNamespace(user_id=uuid4(), role=role)


def project_member(role):
    return SimpleNamespace(role=role)


@pytest.mark.anyio
async def test_superuser_owns_every_project():
    current_user = user(superuser=True)
    target = project()

    with (
        patch.object(access.Project, "filter", return_value=Query(first_value=target)),
        patch.object(access, "check_team_permission", AsyncMock()),
        patch.object(
            access.ProjectMember, "filter", return_value=Query(first_value=None)
        ),
    ):
        result = await access.check_project_access(target.id, current_user)

    assert result.effective_role == "owner"
    assert result.project is target


@pytest.mark.anyio
async def test_team_admin_manages_project_without_membership():
    current_user = user()
    target = project()

    with (
        patch.object(access.Project, "filter", return_value=Query(first_value=target)),
        patch.object(access, "check_team_permission", AsyncMock()),
        patch.object(
            access.TeamMember,
            "filter",
            return_value=Query(first_value=membership("admin")),
        ),
        patch.object(
            access.ProjectMember, "filter", return_value=Query(first_value=None)
        ),
    ):
        result = await access.check_project_access(target.id, current_user, manage=True)

    assert result.effective_role == "owner"
    assert result.project_role is None


@pytest.mark.anyio
async def test_project_viewer_can_read_but_not_write():
    current_user = user()
    target = project()

    with (
        patch.object(access.Project, "filter", return_value=Query(first_value=target)),
        patch.object(access, "check_team_permission", AsyncMock()),
        patch.object(
            access.TeamMember,
            "filter",
            return_value=Query(first_value=membership("member")),
        ),
        patch.object(
            access.ProjectMember,
            "filter",
            return_value=Query(first_value=project_member("viewer")),
        ),
    ):
        read_access = await access.check_project_access(target.id, current_user)
        assert read_access.effective_role == "viewer"

        with pytest.raises(BusinessError) as error:
            await access.check_project_access(target.id, current_user, write=True)

    assert error.value.code == ResponseCode.PROJECT_ACCESS_DENIED


@pytest.mark.anyio
async def test_team_member_without_project_membership_is_rejected():
    current_user = user()
    target = project()

    with (
        patch.object(access.Project, "filter", return_value=Query(first_value=target)),
        patch.object(access, "check_team_permission", AsyncMock()),
        patch.object(
            access.TeamMember,
            "filter",
            return_value=Query(first_value=membership("member")),
        ),
        patch.object(
            access.ProjectMember, "filter", return_value=Query(first_value=None)
        ),
        pytest.raises(BusinessError) as error,
    ):
        await access.check_project_access(target.id, current_user)

    assert error.value.code == ResponseCode.PROJECT_ACCESS_DENIED


@pytest.mark.anyio
async def test_project_editor_cannot_manage_members():
    current_user = user()
    target = project()

    with (
        patch.object(access.Project, "filter", return_value=Query(first_value=target)),
        patch.object(access, "check_team_permission", AsyncMock()),
        patch.object(
            access.TeamMember,
            "filter",
            return_value=Query(first_value=membership("member")),
        ),
        patch.object(
            access.ProjectMember,
            "filter",
            return_value=Query(first_value=project_member("editor")),
        ),
        pytest.raises(BusinessError) as error,
    ):
        await access.check_project_access(target.id, current_user, manage=True)

    assert error.value.code == ResponseCode.PROJECT_ACCESS_DENIED


@pytest.mark.anyio
async def test_project_access_filter_is_unrestricted_for_superuser():
    assert await access.project_access_filter(user(superuser=True)) is None


@pytest.mark.anyio
async def test_project_access_filter_combines_admin_teams_and_memberships():
    current_user = user()
    admin_team_id = uuid4()
    project_id = uuid4()

    class MembershipQuery:
        def values(self, *_args):
            return self

        def __await__(self):
            async def resolve():
                return [
                    {"team_id": admin_team_id, "role": "admin"},
                    {"team_id": uuid4(), "role": "member"},
                ]

            return resolve().__await__()

    class ProjectMembershipQuery:
        def values(self, field):
            assert field == "project_id"
            return self

        def __await__(self):
            async def resolve():
                return [project_id]

            return resolve().__await__()

    with (
        patch.object(access.TeamMember, "filter", return_value=MembershipQuery()),
        patch.object(
            access.ProjectMember, "filter", return_value=ProjectMembershipQuery()
        ),
    ):
        query = await access.project_access_filter(current_user)

    assert query is not None
