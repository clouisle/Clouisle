"""Zero-DB unit tests for Colsland presenter helpers."""

from enum import Enum
from types import SimpleNamespace
from uuid import uuid4

from app.api.v1.colsland import presenters
from app.core.timezone import now_utc


class _SampleEnum(Enum):
    ALPHA = "alpha"


def test_enum_value_and_user_brief():
    assert presenters._enum_value(_SampleEnum.ALPHA) == "alpha"
    assert presenters._enum_value("beta") == "beta"
    assert presenters.user_brief(None) is None
    uid = uuid4()
    user = SimpleNamespace(
        id=uid, username="alice", email="a@example.com", avatar_url=None
    )
    assert presenters.user_brief(user)["username"] == "alice"


def test_serialize_project_member_and_agent():
    ts = now_utc()
    user = SimpleNamespace(
        id=uuid4(), username="bob", email="b@example.com", avatar_url="/a.png"
    )
    project = SimpleNamespace(
        id=uuid4(),
        team_id=uuid4(),
        team=SimpleNamespace(name="Core"),
        name="Proj",
        description="desc",
        icon="icon",
        custom_properties=None,
        created_by=user,
        created_at=ts,
        updated_at=ts,
    )
    proj_out = presenters.serialize_project(project, my_role="owner")
    assert proj_out["team"]["name"] == "Core"
    assert proj_out["member_count"] == 0

    member = SimpleNamespace(id=uuid4(), user=user, role="editor", joined_at=ts)
    assert presenters.serialize_member(member)["role"] == "editor"

    agent = SimpleNamespace(
        id=uuid4(),
        name="Helper",
        description=None,
        avatar_url=None,
        icon=None,
        status=_SampleEnum.ALPHA,
        visibility="team",
    )
    link = SimpleNamespace(id=uuid4(), agent=agent, created_at=ts)
    agent_out = presenters.serialize_agent(link)
    assert agent_out["status"] == "alpha"
    assert agent_out["visibility"] == "team"
