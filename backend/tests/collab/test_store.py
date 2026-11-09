from uuid import uuid4

import pytest
from pycrdt import Doc, Text
from tortoise import Tortoise

from app.collab.store import (
    append_update,
    compact_if_needed,
    has_updates,
    load_updates,
)
from app.models.colsland import Project, ProjectDocument, ProjectDocumentYUpdate
from app.models.user import Team


async def _init_db() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()


async def _create_document():
    team = await Team.create(name="Colsland team")
    project = await Project.create(team_id=team.id, name="Launch")
    return await ProjectDocument.create(project_id=project.id, title="Draft")


@pytest.mark.anyio
async def test_append_and_load_updates_rebuilds_document_state():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        fragment = source.get("document-store", type=Text)
        fragment.insert(0, "hello ")
        first = source.get_update()
        fragment.insert(6, "world")
        second = source.get_update(first)

        await append_update(document.id, first)
        await append_update(document.id, second)

        assert await has_updates(document.id) is True
        rebuilt = Doc()
        for update in await load_updates(document.id):
            rebuilt.apply_update(update)
        assert rebuilt.get_state() == source.get_state()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_compact_merges_rows_and_preserves_state():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        fragment = source.get("document-store", type=Text)
        for index in range(5):
            fragment.insert(index, str(index))
            await append_update(document.id, source.get_update())

        await compact_if_needed(document.id, threshold=3)

        rows = await ProjectDocumentYUpdate.filter(document_id=document.id)
        assert len(rows) == 1
        rebuilt = Doc()
        rebuilt.apply_update(bytes(rows[0].update))
        assert rebuilt.get_state() == source.get_state()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_compact_is_a_noop_below_threshold():
    await _init_db()
    try:
        document = await _create_document()
        source = Doc()
        source.get("document-store", type=Text).insert(0, "x")
        await append_update(document.id, source.get_update())

        await compact_if_needed(document.id, threshold=3)

        assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 1
        assert await has_updates(uuid4()) is False
    finally:
        await Tortoise.close_connections()
