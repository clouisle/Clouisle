from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.colsland import ProjectCustomProperty, ProjectUpdate
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService


def test_project_custom_property_validation_branches():
    with pytest.raises(ValidationError, match="Property key must not be blank"):
        ProjectCustomProperty(id="1", key="   ", type="text", value="a")

    tags_none = ProjectCustomProperty(id="1", key="Tags", type="tags", value=None)
    assert tags_none.value == []

    with pytest.raises(ValidationError, match="list of strings"):
        ProjectCustomProperty(id="1", key="Tags", type="tags", value="not-a-list")

    with pytest.raises(ValidationError, match="must be strings"):
        ProjectCustomProperty(id="1", key="Notes", type="text", value=["a"])  # type: ignore[arg-type]

    tags_clean = ProjectCustomProperty(
        id="1", key="Tags", type="tags", value=[" alpha ", "", "beta "]
    )
    assert tags_clean.value == ["alpha", "beta"]

    assert ProjectUpdate(name="Apollo").custom_properties is None


def test_project_custom_properties_rejects_duplicate_ids():
    with pytest.raises(ValidationError, match="Duplicate custom property id"):
        ProjectUpdate(
            custom_properties=[
                ProjectCustomProperty(id="same", key="First", type="text", value="a"),
                ProjectCustomProperty(id="same", key="Second", type="text", value="b"),
            ]
        )


def test_project_audit_masks_sensitive_custom_properties_and_detects_long_changes():
    long_value = "x" * 520
    before_project = SimpleNamespace(
        name="Apollo",
        description=None,
        icon=None,
        custom_properties=[
            {"id": "1", "key": "Notes", "type": "text", "value": long_value},
            {"id": "2", "key": "api_key", "type": "text", "value": "sk-secret-123456"},
        ],
    )
    after_project = SimpleNamespace(
        name="Apollo",
        description=None,
        icon=None,
        custom_properties=[
            {"id": "1", "key": "Notes", "type": "text", "value": long_value},
            {"id": "2", "key": "api_key", "type": "text", "value": "sk-secret-123456"},
            {"id": "3", "key": "Region", "type": "text", "value": "ap-east-1"},
        ],
    )

    before_snap = AuditLogService.snapshot(before_project, "project")
    after_snap = AuditLogService.snapshot(after_project, "project")

    assert before_snap["custom_properties"][0]["value"] == "x" * 500 + "..."
    assert before_snap["custom_properties"][1]["value"] == "***"

    changes = AuditLogService.build_changes(before_snap, after_snap)
    assert changes is not None
    assert "custom_properties" in changes["before"]
    assert "custom_properties" in changes["after"]
    assert "sk-secret-123456" not in str(changes)
    assert isinstance(changes["after"]["custom_properties"], str)
    assert changes["after"]["custom_properties"].endswith("...")


def test_project_audit_masks_sensitive_tags_and_handles_non_list_or_non_dict():
    project = SimpleNamespace(
        id=uuid4(),
        name="Apollo",
        description=None,
        icon=None,
        custom_properties=[
            {
                "id": "1",
                "key": "access_token",
                "type": "tags",
                "value": ["short", "very-long-secret-token"],
            },
            {"id": "2", "key": "API Key", "type": "text", "value": "abcdefghijkl"},
            {
                "id": "3",
                "key": "Private-Key",
                "type": "text",
                "value": "-----BEGIN PRIVATE KEY-----",
            },
            {"id": "4", "key": "apiKey", "type": "text", "value": "sk-camel-secret"},
            {"id": "5", "key": "accessToken", "type": "text", "value": "tok-camel"},
            "raw-non-dict",
        ],
    )
    snap = AuditLogService.snapshot(project, "project")
    assert snap["custom_properties"][0]["value"] == ["***", "***"]
    assert snap["custom_properties"][1]["value"] == "***"
    assert snap["custom_properties"][2]["value"] == "***"
    assert snap["custom_properties"][3]["value"] == "***"
    assert snap["custom_properties"][4]["value"] == "***"
    assert snap["custom_properties"][5] == "raw-non-dict"

    non_list = SimpleNamespace(
        name="Apollo", description=None, icon=None, custom_properties=None
    )
    assert AuditLogService.snapshot(non_list, "project")["custom_properties"] is None


def test_project_update_accepts_expected_updated_at():
    payload = ProjectUpdate(
        custom_properties=[
            ProjectCustomProperty(id="1", key="Region", type="text", value="us-east-1"),
        ],
        expected_updated_at="2026-01-02T00:00:00Z",  # type: ignore[arg-type]
    )
    assert payload.expected_updated_at is not None
    assert payload.expected_updated_at.year == 2026


@pytest.mark.asyncio
async def test_update_project_custom_properties_optimistic_lock_branches():
    from app.api.v1.colsland.endpoints import projects as projects_ep

    future_ts = datetime.now(timezone.utc) + timedelta(minutes=5)
    project = SimpleNamespace(
        id=uuid4(),
        name="Apollo",
        description=None,
        icon=None,
        custom_properties=[],
        updated_at=future_ts,
    )
    access = SimpleNamespace(project=project)
    user = SimpleNamespace(id=uuid4())
    request = MagicMock()

    qs_conflict = MagicMock()
    qs_conflict.update = AsyncMock(return_value=0)
    with (
        patch.object(
            projects_ep, "check_project_access", AsyncMock(return_value=access)
        ),
        patch.object(projects_ep.Project, "filter", return_value=qs_conflict),
    ):
        with pytest.raises(BusinessError) as exc_info:
            await projects_ep.update_project(
                request=request,
                project_id=project.id,
                project_in=ProjectUpdate(
                    custom_properties=[
                        ProjectCustomProperty(
                            id="p1", key="Region", type="text", value="ap-east-1"
                        )
                    ],
                    expected_updated_at=future_ts - timedelta(seconds=1),
                ),
                current_user=user,
            )
    assert exc_info.value.code == ResponseCode.PROJECT_CONFLICT
    assert exc_info.value.status_code == 409

    qs_ok = MagicMock()
    qs_ok.update = AsyncMock(return_value=1)
    with (
        patch.object(
            projects_ep, "check_project_access", AsyncMock(return_value=access)
        ),
        patch.object(projects_ep.Project, "filter", return_value=qs_ok),
        patch.object(
            projects_ep, "_project_detail", AsyncMock(return_value={"id": project.id})
        ),
        patch.object(projects_ep.AuditLogService, "log", AsyncMock()),
    ):
        await projects_ep.update_project(
            request=request,
            project_id=project.id,
            project_in=ProjectUpdate(
                custom_properties=[
                    ProjectCustomProperty(
                        id="p1", key="Region", type="text", value="ap-east-1"
                    )
                ],
                expected_updated_at=future_ts,
            ),
            current_user=user,
        )
    assert project.updated_at > future_ts
    assert project.custom_properties == [
        {"id": "p1", "key": "Region", "type": "text", "value": "ap-east-1"}
    ]
