import asyncio
from contextlib import suppress
from uuid import uuid4

import pytest
from tortoise import Tortoise

import app.collab.server as server_module
from app.collab.server import CollabWebsocketServer
from app.models.colsland import Project, ProjectDocument
from app.models.user import Team

from tests.collab.fakes import InMemoryBusHub, InMemoryCollabBus


@pytest.mark.anyio
async def test_same_document_loads_once_under_concurrent_access(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(id=uuid4(), name=f"lock_{uuid4().hex[:8]}")
        project = await Project.create(team_id=team.id, name="Launch")
        document = await ProjectDocument.create(project_id=project.id, title="Draft")
        name = str(document.id)

        loads = 0
        original = server_module.load_updates

        async def counting_load(document_id):
            nonlocal loads
            loads += 1
            await asyncio.sleep(0.01)
            return await original(document_id)

        monkeypatch.setattr(server_module, "load_updates", counting_load)
        server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
        task = asyncio.create_task(server.start())
        await server.started.wait()
        try:
            await asyncio.gather(*(server.get_room(name) for _ in range(4)))
        finally:
            await server.stop()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        assert loads == 1
        assert name in server.rooms
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_different_documents_load_independently(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        team = await Team.create(id=uuid4(), name=f"lock_{uuid4().hex[:8]}")
        project = await Project.create(team_id=team.id, name="Launch")
        first = await ProjectDocument.create(project_id=project.id, title="A")
        second = await ProjectDocument.create(project_id=project.id, title="B")

        concurrent = 0
        peak = 0
        original = server_module.load_updates

        async def tracking_load(document_id):
            nonlocal concurrent, peak
            concurrent += 1
            peak = max(peak, concurrent)
            await asyncio.sleep(0.02)
            try:
                return await original(document_id)
            finally:
                concurrent -= 1

        monkeypatch.setattr(server_module, "load_updates", tracking_load)
        server = CollabWebsocketServer(bus=InMemoryCollabBus(InMemoryBusHub()))
        task = asyncio.create_task(server.start())
        await server.started.wait()
        try:
            await asyncio.gather(
                server.get_room(str(first.id)),
                server.get_room(str(second.id)),
            )
        finally:
            await server.stop()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        assert peak == 2
    finally:
        await Tortoise.close_connections()
