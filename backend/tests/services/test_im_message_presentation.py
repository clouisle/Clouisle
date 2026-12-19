from app.services.im_message_presentation import (
    presentation_for_direct_message,
    presentation_for_notification,
)


def test_notification_presentation_classification() -> None:
    assert presentation_for_notification("workflow.pause_pending") == {
        "kind": "action",
        "card_type": "workflow_pause",
        "version": 1,
    }
    assert presentation_for_notification("tool.approval_pending") == {
        "kind": "action",
        "card_type": "tool_approval",
        "version": 1,
    }
    assert presentation_for_notification("colsland.document_mention") == {
        "kind": "action",
        "card_type": "document_mention",
        "version": 1,
    }
    assert presentation_for_notification("workflow.run_failed") == {
        "kind": "markdown",
        "version": 1,
    }
    assert presentation_for_notification("custom.admin.notice") == {
        "kind": "markdown",
        "version": 1,
    }
    assert presentation_for_notification(
        "workflow.run_failed", has_team_context=True
    ) == {
        "kind": "card",
        "card_type": "team_notice",
        "version": 1,
    }
    assert presentation_for_notification(
        "workflow.pause_pending", has_team_context=True
    ) == {
        "kind": "action",
        "card_type": "workflow_pause",
        "version": 1,
    }


def test_direct_message_presentation_classification() -> None:
    assert presentation_for_direct_message("text") == {
        "kind": "markdown",
        "version": 1,
    }
    assert presentation_for_direct_message("markdown") == {
        "kind": "markdown",
        "version": 1,
    }
    assert presentation_for_direct_message("file") == {
        "kind": "attachment",
        "version": 1,
    }
