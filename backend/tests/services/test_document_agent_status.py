"""Project-linked agents must still be published and team/public visible."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.v1.colsland.endpoints.documents import _require_project_agent_callable
from app.models.agent import AgentStatus, AgentVisibility
from app.schemas.response import BusinessError, ResponseCode


def _agent(status, visibility):
    return SimpleNamespace(status=status, visibility=visibility)


def test_draft_agent_is_rejected():
    with pytest.raises(BusinessError) as exc_info:
        _require_project_agent_callable(_agent(AgentStatus.DRAFT, AgentVisibility.TEAM))

    assert exc_info.value.code == ResponseCode.AGENT_NOT_PUBLISHED


def test_private_agent_is_rejected():
    with pytest.raises(BusinessError) as exc_info:
        _require_project_agent_callable(
            _agent(AgentStatus.PUBLISHED, AgentVisibility.PRIVATE)
        )

    assert exc_info.value.code == ResponseCode.PROJECT_AGENT_NOT_AVAILABLE


@pytest.mark.parametrize("visibility", [AgentVisibility.TEAM, AgentVisibility.PUBLIC])
def test_published_team_or_public_agent_is_callable(visibility):
    _require_project_agent_callable(_agent(AgentStatus.PUBLISHED, visibility))
