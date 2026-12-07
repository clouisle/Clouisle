from uuid import uuid4

import pytest
from pycrdt import Doc, Text
from tortoise import Tortoise

from app.collab.server import CollabStateTooLarge, CollabWebsocketServer
from app.core.config import settings
from app.models.colsland import Project, ProjectDocument, ProjectDocumentYUpdate
from app.models.user import Team

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


@pytest.mark.anyio
async def test_room_creation_rejects_oversized_state(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(id=uuid4(), name=f"state_{uuid4().hex[:8]}")
        project = await Project.create(team_id=team.id, name="Launch")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")

        source = Doc()
        source.get("document-store", type=Text).insert(0, "x" * 256)
        await ProjectDocumentYUpdate.create(
            document_id=document.id, update=source.get_update()
        )

        monkeypatch.setattr(settings, "COLLAB_MAX_STATE_BYTES", 16)
        server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))

        with pytest.raises(CollabStateTooLarge):
            await server._create_room(str(document.id))
        assert str(document.id) not in server.rooms
    finally:
        await Tortoise.close_connections()
