from tortoise import Tortoise

import pytest

from app.api.v1.colsland.endpoints.projects import _available_agents
from app.models.agent import Agent, AgentStatus, AgentVisibility
from app.models.colsland import Project, ProjectAgent
from app.models.user import Team


@pytest.mark.anyio
async def test_available_agents_excludes_linked_and_unpublished_agents():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        team = await Team.create(name="Colsland team")
        project = await Project.create(team_id=team.id, name="Launch")
        linked = await Agent.create(
            team_id=team.id,
            name="Linked",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
        )
        await Agent.create(
            team_id=team.id,
            name="Available",
            status=AgentStatus.PUBLISHED,
            visibility=AgentVisibility.TEAM,
        )
        await Agent.create(
            team_id=team.id,
            name="Draft",
            status=AgentStatus.DRAFT,
            visibility=AgentVisibility.TEAM,
        )
        await ProjectAgent.create(project_id=project.id, agent_id=linked.id)

        agents = await _available_agents(project)

        assert [agent.name for agent in agents] == ["Available"]
    finally:
        await Tortoise.close_connections()
