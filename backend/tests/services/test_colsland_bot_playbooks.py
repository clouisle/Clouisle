from __future__ import annotations

import json
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.user import Permission, Role, User
from app.services.colsland_bot import ensure_colsland_bot
from app.services.colsland_bot_playbooks import _user_can_view_topic
from app.services.colsland_bot_platform_tools import (
    build_colsland_bot_platform_tools,
    execute_colsland_bot_platform_tool,
)
from app.services.tool_discovery import CORE_TOOL_NAMES
from app.utils.tool_output import render_tool_output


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


@pytest.mark.anyio
async def test_platform_get_guide_permission_scoping_and_rendering():
    await _init_db()
    try:
        assert "platform_get_guide" in CORE_TOOL_NAMES

        plain = await _create_user("plain_guide")
        author = await _create_user("author_guide", permissions=("workflow:read",))
        ops_admin = await _create_user(
            "ops_guide", permissions=("audit:read",)
        )
        wildcard_admin = await _create_user("wild_guide", permissions=("*",))
        dashboard_admin = await _create_user(
            "dash_guide", permissions=("admin:dashboard:access",)
        )
        superuser = await _create_user("super_guide", is_superuser=True)

        _, plain_bot = await ensure_colsland_bot(plain)
        _, author_bot = await ensure_colsland_bot(author)
        _, ops_bot = await ensure_colsland_bot(ops_admin)
        _, wild_bot = await ensure_colsland_bot(wildcard_admin)
        _, dash_bot = await ensure_colsland_bot(dashboard_admin)
        _, super_bot = await ensure_colsland_bot(superuser)

        # Plain user only sees navigation & workspace.
        plain_schemas = await build_colsland_bot_platform_tools(plain_bot, plain.id)
        plain_guide_schema = next(
            s for s in plain_schemas if s["function"]["name"] == "platform_get_guide"
        )
        assert plain_guide_schema["function"]["parameters"]["properties"]["topic"][
            "enum"
        ] == [
            "index",
            "navigation",
            "workspace",
        ]

        plain_index = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide", {}, agent=plain_bot, user=plain
            )
        )
        assert [t["name"] for t in plain_index["topics"]] == ["navigation", "workspace"]

        # Plain user cannot load admin-ops or app-authoring or unknown topics.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide",
                {"topic": "admin-ops"},
                agent=plain_bot,
                user=plain,
            )
        )
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide", {"topic": "unknown"}, agent=plain_bot, user=plain
            )
        )

        # Unknown topic helper returns False directly.
        assert _user_can_view_topic(plain, "does-not-exist") is False

        # Author sees app-authoring but not admin-ops.
        author_index = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide", {"topic": "index"}, agent=author_bot, user=author
            )
        )
        assert [t["name"] for t in author_index["topics"]] == [
            "navigation",
            "app-authoring",
            "workspace",
        ]

        # Delegated audit:read and wildcard permissions see admin-ops.
        ops_guide = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide",
                {"topic": "admin-ops"},
                agent=ops_bot,
                user=ops_admin,
            )
        )
        assert "admin_create_model" in ops_guide["guide"]
        wild_guide = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide",
                {"topic": "admin-ops"},
                agent=wild_bot,
                user=wildcard_admin,
            )
        )
        assert "admin_create_model" in wild_guide["guide"]
        # Other admin:* permissions do not expose admin-ops.
        assert "error" in json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide",
                {"topic": "admin-ops"},
                agent=dash_bot,
                user=dashboard_admin,
            )
        )

        # Superuser sees all 4 topics and compact renderer prints raw markdown.
        super_index = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide", {}, agent=super_bot, user=superuser
            )
        )
        assert [t["name"] for t in super_index["topics"]] == [
            "navigation",
            "admin-ops",
            "app-authoring",
            "workspace",
        ]
        nav = json.loads(
            await execute_colsland_bot_platform_tool(
                "platform_get_guide",
                {"topic": "navigation"},
                agent=super_bot,
                user=superuser,
            )
        )
        rendered = render_tool_output("platform_get_guide", nav)
        assert rendered.startswith("# Platform Tool Navigation")
        assert "\\n" not in rendered
    finally:
        await Tortoise.close_connections()
