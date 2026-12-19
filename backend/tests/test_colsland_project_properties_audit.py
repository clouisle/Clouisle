from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.colsland import ProjectCustomProperty, ProjectUpdate
from app.services.audit_log import AuditLogService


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
    assert before_snap["custom_properties"][1]["value"] == "sk-secre***"

    changes = AuditLogService.build_changes(before_snap, after_snap)
    assert changes is not None
    assert "custom_properties" in changes["before"]
    assert "custom_properties" in changes["after"]
    assert "sk-secret-123456" not in str(changes)
    assert isinstance(changes["after"]["custom_properties"], str)
    assert changes["after"]["custom_properties"].endswith("...")


def test_project_audit_masks_sensitive_tags_property():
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
        ],
    )
    snap = AuditLogService.snapshot(project, "project")
    assert snap["custom_properties"][0]["value"] == ["***", "very-lon***"]


def test_project_update_accepts_expected_updated_at():
    payload = ProjectUpdate(
        custom_properties=[
            ProjectCustomProperty(id="1", key="Region", type="text", value="us-east-1"),
        ],
        expected_updated_at="2026-01-02T00:00:00Z",  # type: ignore[arg-type]
    )
    assert payload.expected_updated_at is not None
    assert payload.expected_updated_at.year == 2026
