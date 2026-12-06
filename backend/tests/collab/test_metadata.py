from uuid import uuid4

import pytest
from pycrdt import Doc, Map
from tortoise import Tortoise

from app.collab.server import CollabWebsocketServer
from app.core.timezone import now_utc
from app.models.colsland import Project, ProjectDocument
from app.models.user import Team, User

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


class FakeRoom:
    def __init__(self, ydoc: Doc):
        self.ydoc = ydoc
        self.stopped = False

    async def stop(self) -> None:
        self.stopped = True


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    user = await User.create(
        id=uuid4(),
        username=f"collab_{uuid4().hex[:8]}",
        email=f"{uuid4().hex}@collab.test",
        hashed_password="x",
    )
    team = await Team.create(id=uuid4(), name=f"collab_{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Launch")
    document = await ProjectDocument.create(project_id=project.id, title="Draft")
    return user, document


def _server_with_room(name: str, ydoc: Doc):
    server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
    room = FakeRoom(ydoc)
    server.rooms[name] = room
    server._dirty.add(name)
    return server, room


@pytest.mark.anyio
async def test_flush_room_writes_title_and_revision():
    user, document = await _setup()
    try:
        ydoc = Doc()
        ydoc.get("document-meta", type=Map)["title"] = "  Renamed  "
        name = str(document.id)
        server, _room = _server_with_room(name, ydoc)
        server.note_author(name, user.id)

        await server.flush_dirty_rooms()

        stored = await ProjectDocument.get(id=document.id)
        assert stored.title == "Renamed"
        assert stored.revision == document.revision + 1
        assert stored.updated_by_id == user.id
        assert server._dirty == set()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_flush_room_closes_room_when_document_is_trashed():
    _user, document = await _setup()
    try:
        await ProjectDocument.filter(id=document.id).update(deleted_at=now_utc())
        ydoc = Doc()
        name = str(document.id)
        server, room = _server_with_room(name, ydoc)

        await server.flush_dirty_rooms()

        assert name not in server.rooms
        assert room.stopped is True
    finally:
        await Tortoise.close_connections()
