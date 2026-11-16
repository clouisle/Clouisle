from datetime import UTC, datetime
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.api.v1.colsland.endpoints import documents
from app.models.colsland import (
    Project,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectMember,
)
from app.models.user import (
    Permission,
    Role,
    Team,
    TeamMember,
    User,
)
from app.schemas.response import BusinessError, ResponseCode


async def _grant(user: User, *codes: str) -> None:
    role = await Role.create(name=f"role-{uuid4().hex[:12]}")
    for code in codes:
        permission, _ = await Permission.get_or_create(
            code=code, defaults={"scope": code.split(":")[0]}
        )
        await role.permissions.add(permission)
    await user.roles.add(role)


async def _user(
    username: str,
    *,
    is_active: bool = True,
    approval_status: str = "approved",
    is_superuser: bool = False,
    avatar_url: str | None = None,
) -> User:
    return await User.create(
        username=username,
        email=f"{username}@example.com",
        hashed_password="x",
        is_active=is_active,
        approval_status=approval_status,
        is_superuser=is_superuser,
        avatar_url=avatar_url,
    )


async def _setup(*, folder: bool = True):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name=f"Team {uuid4().hex}")
    project = await Project.create(team_id=team.id, name="Launch")
    folder_row = (
        await ProjectAssetFolder.create(project_id=project.id, name="Docs")
        if folder
        else None
    )
    document = await ProjectDocument.create(
        project_id=project.id,
        folder_id=folder_row.id if folder_row else None,
        title="Draft",
    )
    return team, project, document


async def _actor(
    team: Team,
    project: Project,
    *,
    username: str = "actor",
    project_role: str | None = "editor",
    permissions: tuple[str, ...] = ("project:update", "project:read"),
) -> User:
    user = await _user(username)
    await TeamMember.create(team_id=team.id, user_id=user.id, role="member")
    if project_role is not None:
        await ProjectMember.create(
            project_id=project.id, user_id=user.id, role=project_role
        )
    await _grant(user, *permissions)
    refreshed = (
        await User.filter(id=user.id).prefetch_related("roles__permissions").first()
    )
    assert refreshed is not None
    return refreshed


async def _member(
    team: Team,
    project: Project,
    username: str,
    *,
    team_role: str | None = "member",
    project_role: str | None = "editor",
    permissions: tuple[str, ...] = ("project:read",),
    **user_kwargs,
) -> User:
    user = await _user(username, **user_kwargs)
    if team_role:
        await TeamMember.create(team_id=team.id, user_id=user.id, role=team_role)
    if project_role is not None:
        await ProjectMember.create(
            project_id=project.id, user_id=user.id, role=project_role
        )
    if permissions:
        await _grant(user, *permissions)
    return user


async def _candidates(
    project: Project,
    document: ProjectDocument,
    actor: User,
    *,
    query: str = "",
    cursor: str | None = None,
    limit: int = 20,
):
    return await documents.list_document_mention_candidates(
        project_id=project.id,
        document_id=document.id,
        query=query,
        cursor=cursor,
        limit=limit,
        current_user=actor,
    )


@pytest.mark.anyio
async def test_candidates_include_only_readable_project_members():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project)
        editor = await _member(team, project, "editor", avatar_url="https://a/e.png")
        viewer = await _member(
            team, project, "viewer", team_role="viewer", project_role="viewer"
        )
        superuser = await _member(
            team, project, "superuser", permissions=(), is_superuser=True
        )
        await _member(team, project, "inactive", is_active=False)
        await _member(team, project, "pending", approval_status="pending")
        await _member(team, project, "non-member", project_role=None)
        await _member(team, project, "team-admin", team_role="admin", project_role=None)
        await _member(team, project, "no-global-read", permissions=())
        await _member(team, project, "orphan-project-member", team_role=None)

        result = await _candidates(project, document, actor)

        items = result["data"].items
        assert [item.username for item in items] == [
            "editor",
            "superuser",
            "viewer",
        ]
        assert [item.id for item in items] == [editor.id, superuser.id, viewer.id]
        assert items[0].avatar_url == "https://a/e.png"
        for item in items:
            assert set(item.model_dump()) == {"id", "username", "avatar_url"}
        assert all(item.id != actor.id for item in items)
        assert result["data"].next_cursor is None
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_candidates_support_username_search():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project)
        await _member(team, project, "Alice")
        await _member(team, project, "alina")
        await _member(team, project, "Bob")

        result = await _candidates(project, document, actor, query="ali")

        assert [item.username for item in result["data"].items] == ["Alice", "alina"]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_candidates_paginate_by_username_with_opaque_cursor():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project)
        anna = await _member(team, project, "Anna")
        ben = await _member(team, project, "Ben")
        cara = await _member(team, project, "Cara")

        first = await _candidates(project, document, actor, limit=2)
        first_items = first["data"].items
        assert [item.username for item in first_items] == ["Anna", "Ben"]
        assert first["data"].next_cursor is not None
        assert "Ben" not in first["data"].next_cursor

        second = await _candidates(
            project,
            document,
            actor,
            cursor=first["data"].next_cursor,
            limit=2,
        )
        assert [item.username for item in second["data"].items] == ["Cara"]
        assert second["data"].next_cursor is None

        combined = [item.id for item in first_items] + [
            item.id for item in second["data"].items
        ]
        assert combined == [anna.id, ben.id, cara.id]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_invalid_cursor_is_rejected():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project)

        with pytest.raises(BusinessError) as error:
            await _candidates(project, document, actor, cursor="not-a-cursor")

        assert error.value.code == ResponseCode.BAD_REQUEST
        assert error.value.status_code == 400
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_viewer_cannot_list_candidates():
    team, project, document = await _setup()
    try:
        viewer = await _actor(team, project, project_role="viewer")

        with pytest.raises(BusinessError) as error:
            await _candidates(project, document, viewer)

        assert error.value.code == ResponseCode.PROJECT_ACCESS_DENIED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_actor_without_project_membership_is_denied():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project, project_role=None)

        with pytest.raises(BusinessError) as error:
            await _candidates(project, document, actor)

        assert error.value.code == ResponseCode.PROJECT_ACCESS_DENIED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_actor_without_global_write_permission_is_rejected():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project, permissions=("project:read",))

        with pytest.raises(BusinessError) as error:
            await _candidates(project, document, actor)

        assert error.value.code == ResponseCode.PERMISSION_DENIED
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_deleted_document_and_trashed_folder_are_not_found():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project)

        deleted = await ProjectDocument.create(
            project_id=project.id,
            folder_id=document.folder_id,
            title="Deleted",
            deleted_at=datetime.now(UTC),
        )
        with pytest.raises(BusinessError) as error:
            await _candidates(project, deleted, actor)
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND

        trashed_folder = await ProjectAssetFolder.create(
            project_id=project.id, name="Trash", deleted_at=datetime.now(UTC)
        )
        trashed_document = await ProjectDocument.create(
            project_id=project.id, folder_id=trashed_folder.id, title="In trash"
        )
        with pytest.raises(BusinessError) as error:
            await _candidates(project, trashed_document, actor)
        assert error.value.code == ResponseCode.PROJECT_DOCUMENT_NOT_FOUND
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_candidates_are_scoped_to_the_project_team():
    team, project, document = await _setup()
    try:
        actor = await _actor(team, project)
        other_team = await Team.create(name=f"Other {uuid4().hex}")
        outsider = await _user("outsider")
        await TeamMember.create(team_id=other_team.id, user_id=outsider.id)
        await _grant(outsider, "project:read")
        # Explicit project membership without membership in the project team
        # must not make the user mentionable.
        await ProjectMember.create(project_id=project.id, user_id=outsider.id)

        result = await _candidates(project, document, actor)

        assert result["data"].items == []
        assert result["data"].next_cursor is None
    finally:
        await Tortoise.close_connections()
