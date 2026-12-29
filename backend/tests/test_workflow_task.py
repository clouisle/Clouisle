from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from app.models.workflow import RunStatus
from app.tasks.workflow import (
    cancel_workflow_task,
    resume_workflow_task,
    run_workflow_task,
)

RUN_ID = "11111111-1111-1111-1111-111111111111"
WORKFLOW_ID = "22222222-2222-2222-2222-222222222222"
USER_ID = "33333333-3333-3333-3333-333333333333"
TEAM_ID = "44444444-4444-4444-4444-444444444444"


def test_run_workflow_task_returns_outputs_after_success():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(return_value=UUID(RUN_ID))
    run = SimpleNamespace(status=RunStatus.SUCCESS, outputs={"answer": "done"})

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
    ):
        workflow_run.filter.return_value.first = AsyncMock(return_value=run)
        result = run_workflow_task.run(
            RUN_ID,
            WORKFLOW_ID,
            {"question": "hello"},
            USER_ID,
            TEAM_ID,
            True,
        )

    assert result == {
        "status": "success",
        "run_id": UUID(RUN_ID),
        "outputs": {"answer": "done"},
    }
    orchestrator.run_with_run_id.assert_awaited_once_with(
        run_id=UUID(RUN_ID),
        workflow_id=UUID(WORKFLOW_ID),
        inputs={"question": "hello"},
        user_id=UUID(USER_ID),
        team_id=UUID(TEAM_ID),
        stream=True,
        is_debug=True,
    )


def test_resume_workflow_task_replays_waiting_run():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(return_value=UUID(RUN_ID))
    run = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.WAITING,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={"question": "hello"},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        outputs={"answer": "done"},
        finished_at=None,
    )
    completed_run = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.SUCCESS,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={"question": "hello"},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        outputs={"answer": "done"},
        finished_at=None,
    )

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
    ):
        workflow_run.filter.return_value.first = AsyncMock(
            side_effect=[run, completed_run]
        )
        workflow_run.filter.return_value.update = AsyncMock(return_value=1)
        result = resume_workflow_task.run(RUN_ID)

    assert result == {
        "status": "success",
        "run_id": UUID(RUN_ID),
        "outputs": {"answer": "done"},
    }
    orchestrator.run_with_run_id.assert_awaited_once_with(
        run_id=UUID(RUN_ID),
        workflow_id=UUID(WORKFLOW_ID),
        inputs={"question": "hello"},
        user_id=UUID(USER_ID),
        team_id=None,
        stream=True,
        is_debug=False,
        resume=True,
    )


def test_resume_workflow_task_reports_waiting_when_run_parks_again():
    """A multi-pause workflow reports 'waiting' instead of a false success."""
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(return_value=UUID(RUN_ID))
    run = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.WAITING,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        outputs=None,
        finished_at=None,
    )
    parked_again = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.WAITING,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        outputs=None,
        finished_at=None,
    )

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
    ):
        workflow_run.filter.return_value.first = AsyncMock(
            side_effect=[run, parked_again]
        )
        workflow_run.filter.return_value.update = AsyncMock(return_value=1)
        result = resume_workflow_task.run(RUN_ID)

    assert result == {"status": "waiting", "run_id": UUID(RUN_ID)}


def test_run_workflow_task_reports_missing_final_run():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(return_value=UUID(RUN_ID))

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch(
            "app.tasks.workflow.get_default_language",
            new=AsyncMock(return_value="en"),
        ),
        patch("app.tasks.workflow.t", return_value="run missing") as translate,
    ):
        workflow_run.filter.return_value.first = AsyncMock(return_value=None)
        result = run_workflow_task.run(RUN_ID, WORKFLOW_ID, {}, None)

    assert result == {"status": "error", "message": "run missing"}
    translate.assert_called_once_with(
        "workflow_run_not_found_after_execution", lang="en"
    )


def test_run_workflow_task_marks_run_failed_on_execution_error():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(side_effect=RuntimeError("internal"))
    run = SimpleNamespace(
        id=UUID(RUN_ID),
        workflow_id=UUID(WORKFLOW_ID),
        status=RunStatus.RUNNING,
        error_message=None,
        created_at=datetime.now(timezone.utc),
        started_at=None,
        finished_at=None,
        total_duration_ms=None,
        total_token_usage={},
        save=AsyncMock(),
    )
    workflow = SimpleNamespace(id=UUID(WORKFLOW_ID), name="Flow", team_id=None)

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch("app.tasks.workflow.Workflow.filter") as workflow_filter,
        patch(
            "app.tasks.workflow.translate_public_workflow_error",
            return_value="safe error",
        ),
    ):
        workflow_run.filter.return_value.update = AsyncMock(return_value=1)
        workflow_run.filter.return_value.first = AsyncMock(return_value=run)
        workflow_filter.return_value.first = AsyncMock(return_value=workflow)
        result = run_workflow_task.run(RUN_ID, WORKFLOW_ID, {}, None)

    assert result == {"status": "error", "message": "safe error"}
    assert run.status == RunStatus.FAILED
    assert run.error_message == "safe error"
    workflow_run.filter.return_value.update.assert_awaited_once()


def test_run_workflow_task_creates_an_event_loop_when_none_is_available():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(return_value=UUID(RUN_ID))
    run = SimpleNamespace(outputs={})
    loop = MagicMock()
    loop.run_until_complete.side_effect = lambda coroutine: (
        coroutine.close() or {"status": "success"}
    )

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch("asyncio.get_event_loop", side_effect=RuntimeError),
        patch("asyncio.new_event_loop", return_value=loop),
        patch("asyncio.set_event_loop") as set_event_loop,
    ):
        workflow_run.filter.return_value.first = AsyncMock(return_value=run)
        assert run_workflow_task.run(RUN_ID, WORKFLOW_ID, {}, None) == {
            "status": "success"
        }

    set_event_loop.assert_called_once_with(loop)


def test_cancel_workflow_task_creates_an_event_loop_when_none_is_available():
    loop = MagicMock()
    loop.run_until_complete.side_effect = lambda coroutine: (
        coroutine.close() or {"status": "success"}
    )

    with (
        patch("asyncio.get_event_loop", side_effect=RuntimeError),
        patch("asyncio.new_event_loop", return_value=loop),
        patch("asyncio.set_event_loop") as set_event_loop,
    ):
        assert cancel_workflow_task.run(RUN_ID) == {"status": "success"}

    set_event_loop.assert_called_once_with(loop)


def test_cancel_workflow_task_returns_or_translates_result():
    orchestrator = MagicMock()
    orchestrator.cancel = AsyncMock(return_value=True)

    with patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator):
        assert cancel_workflow_task.run(RUN_ID) == {
            "status": "success",
            "cancelled": True,
        }

    orchestrator.cancel = AsyncMock(side_effect=RuntimeError("internal"))
    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch(
            "app.tasks.workflow.translate_public_workflow_error",
            return_value="safe error",
        ),
    ):
        assert cancel_workflow_task.run(RUN_ID) == {
            "status": "error",
            "message": "safe error",
        }


def test_resume_workflow_task_reports_missing_run():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock()

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch(
            "app.tasks.workflow.get_default_language",
            new=AsyncMock(return_value="en"),
        ),
        patch("app.tasks.workflow.t", return_value="run missing") as translate,
    ):
        workflow_run.filter.return_value.first = AsyncMock(return_value=None)
        result = resume_workflow_task.run(RUN_ID)

    assert result == {"status": "error", "message": "run missing"}
    translate.assert_called_once_with(
        "workflow_run_not_found_after_execution", lang="en"
    )
    orchestrator.run_with_run_id.assert_not_awaited()


def test_resume_workflow_task_reports_run_not_waiting():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock()
    run = SimpleNamespace(
        status=RunStatus.SUCCESS,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        outputs=None,
    )

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch(
            "app.tasks.workflow.get_default_language",
            new=AsyncMock(return_value="en"),
        ),
        patch("app.tasks.workflow.t", return_value="not waiting") as translate,
    ):
        workflow_run.filter.return_value.first = AsyncMock(return_value=run)
        workflow_run.filter.return_value.update = AsyncMock(return_value=0)
        result = resume_workflow_task.run(RUN_ID)

    assert result == {"status": "error", "message": "not waiting"}
    translate.assert_called_once_with("workflow_run_not_waiting", lang="en")
    orchestrator.run_with_run_id.assert_not_awaited()


def test_resume_workflow_task_marks_run_failed_on_execution_error():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(side_effect=RuntimeError("internal"))
    run = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.WAITING,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        outputs={"newer": "orchestrator state"},
        error_message=None,
        created_at=datetime.now(timezone.utc),
        started_at=None,
        finished_at=None,
        total_duration_ms=None,
        total_token_usage={},
        save=AsyncMock(),
    )
    failed_run = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.FAILED,
        workflow_id=UUID(WORKFLOW_ID),
        total_token_usage={"prompt": 2},
    )
    workflow = SimpleNamespace(id=UUID(WORKFLOW_ID), name="Flow", team_id=None)
    initial_query = MagicMock()
    initial_query.first = AsyncMock(return_value=run)
    claim_query = MagicMock()
    claim_query.update = AsyncMock(return_value=1)
    failure_query = MagicMock()
    failure_query.update = AsyncMock(return_value=1)
    fresh_query = MagicMock()
    fresh_query.first = AsyncMock(return_value=failed_run)
    summary = AsyncMock()
    progress = AsyncMock()

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch("app.tasks.workflow.Workflow.filter") as workflow_filter,
        patch(
            "app.services.workflow.orchestrator._persist_observability_progress",
            new=progress,
        ),
        patch(
            "app.services.workflow.orchestrator._persist_observability_summary",
            new=summary,
        ),
        patch(
            "app.tasks.workflow.translate_public_workflow_error",
            return_value="safe error",
        ),
    ):
        workflow_run.filter.side_effect = [
            initial_query,
            claim_query,
            failure_query,
            fresh_query,
        ]
        workflow_filter.return_value.first = AsyncMock(return_value=workflow)
        result = resume_workflow_task.run(RUN_ID)

    assert result == {"status": "error", "message": "safe error"}
    assert workflow_run.filter.call_args_list[2].kwargs == {
        "id": UUID(RUN_ID),
        "status": RunStatus.RUNNING,
    }
    failure_update = failure_query.update.await_args.kwargs
    assert set(failure_update) == {"status", "error_message", "finished_at"}
    assert failure_update["status"] == RunStatus.FAILED
    assert failure_update["error_message"] == "safe error"
    assert failure_update["finished_at"].tzinfo == timezone.utc
    assert run.status == RunStatus.RUNNING
    run.save.assert_not_awaited()
    summary.assert_awaited_once_with(failed_run, workflow, "failed")


def test_resume_workflow_task_preserves_a_run_changed_during_failure():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(side_effect=RuntimeError("internal"))
    run = SimpleNamespace(
        id=UUID(RUN_ID),
        status=RunStatus.WAITING,
        workflow_id=UUID(WORKFLOW_ID),
        inputs={},
        triggered_by_id=UUID(USER_ID),
        is_debug=False,
        save=AsyncMock(),
    )
    initial_query = MagicMock()
    initial_query.first = AsyncMock(return_value=run)
    claim_query = MagicMock()
    claim_query.update = AsyncMock(return_value=1)
    failure_query = MagicMock()
    failure_query.update = AsyncMock(return_value=0)
    summary = AsyncMock()

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch(
            "app.services.workflow.orchestrator._persist_observability_progress",
            new=AsyncMock(),
        ),
        patch(
            "app.services.workflow.orchestrator._persist_observability_summary",
            new=summary,
        ),
        patch(
            "app.tasks.workflow.translate_public_workflow_error",
            return_value="safe error",
        ),
    ):
        workflow_run.filter.side_effect = [initial_query, claim_query, failure_query]
        result = resume_workflow_task.run(RUN_ID)

    assert result == {"status": "error", "message": "safe error"}
    assert workflow_run.filter.call_args_list[2].kwargs == {
        "id": UUID(RUN_ID),
        "status": RunStatus.RUNNING,
    }
    failure_query.update.assert_awaited_once()
    run.save.assert_not_awaited()
    summary.assert_not_awaited()


def test_run_workflow_task_syncs_bot_activity_on_failure():
    orchestrator = MagicMock()
    orchestrator.run_with_run_id = AsyncMock(side_effect=RuntimeError("boom"))
    run = SimpleNamespace(
        id=UUID(RUN_ID),
        workflow_id=UUID(WORKFLOW_ID),
        status=RunStatus.RUNNING,
        error_message=None,
        finished_at=None,
        save=AsyncMock(),
    )
    sync_terminal = AsyncMock()

    with (
        patch("app.services.workflow.WorkflowOrchestrator", return_value=orchestrator),
        patch("app.tasks.workflow.WorkflowRun") as workflow_run,
        patch("app.tasks.workflow.Workflow") as workflow_cls,
        patch(
            "app.services.workflow.orchestrator._persist_observability_summary",
            new=AsyncMock(),
        ),
        patch(
            "app.tasks.workflow.translate_public_workflow_error",
            return_value="safe boom",
        ),
        patch(
            "app.services.bot_activity.sync_bot_activity_terminal",
            new=sync_terminal,
        ),
    ):
        workflow_run.filter.return_value.update = AsyncMock(return_value=1)
        workflow_run.filter.return_value.first = AsyncMock(return_value=run)
        workflow_cls.filter.return_value.first = AsyncMock(return_value=None)
        result = run_workflow_task.run(
            RUN_ID,
            WORKFLOW_ID,
            {"question": "hello"},
            USER_ID,
            TEAM_ID,
            False,
        )

    assert result == {"status": "error", "message": "safe boom"}
    sync_terminal.assert_awaited_once()
    assert sync_terminal.await_args.args == (UUID(RUN_ID),)
    assert sync_terminal.await_args.kwargs["error_message"] == "safe boom"
