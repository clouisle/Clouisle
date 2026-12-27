from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.llm.tools.sandbox_files import (
    SandboxArtifactTool,
    SandboxEditTool,
    SandboxReadTool,
    SandboxWriteTool,
    _HASHLINE_SNAPSHOT_DIR,
    _normalize_workspace_path,
    _runtime_workspace_path,
)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("report.txt", "/workspace/report.txt"),
        (" /workspace/output/report.txt ", "/workspace/output/report.txt"),
        ("/workspace", "/workspace"),
    ],
)
def test_workspace_path_helpers_normalize_safe_paths(path, expected):
    normalized = _normalize_workspace_path(path)

    assert normalized == expected
    assert _runtime_workspace_path(normalized) == (
        "." if normalized == "/workspace" else normalized.removeprefix("/workspace/")
    )


@pytest.mark.parametrize(
    "path", ["", "   ", "/tmp/report.txt", "../report.txt", "/workspace/../secret.txt"]
)
def test_workspace_path_helpers_reject_missing_or_unsafe_paths(path):
    with pytest.raises(
        ValueError, match="path (is required|must stay inside /workspace)"
    ):
        _normalize_workspace_path(path)


def test_artifact_specs_transform_payload_and_reject_invalid_types():
    tool = SandboxArtifactTool(session_id="session-helper-coverage")

    specs = tool._build_artifact_specs(
        [
            "report.txt",
            {"path": "/workspace/output/数据.csv", "optional": 1, "description": 42},
        ]
    )

    assert [(spec.path, spec.optional, spec.description) for spec in specs] == [
        ("/workspace/report.txt", False, None),
        ("/workspace/output/数据.csv", True, "42"),
    ]
    with pytest.raises(ValueError, match="paths must be a list"):
        tool._build_artifact_specs("report.txt")
    with pytest.raises(
        ValueError, match="artifact path item must be a string or object"
    ):
        tool._build_artifact_specs([1])
    with pytest.raises(ValueError, match="artifact path is required"):
        tool._build_artifact_specs([{}])


def test_artifact_result_serializes_download_payload_and_error_output():
    result = SandboxArtifactTool()._result(
        success=False,
        files=[
            {
                "path": "/workspace/数据.csv",
                "filename": "数据.csv",
                "url": "/files/data.csv",
                "size": 2,
                "content_type": "text/csv",
            }
        ],
        error="missing file",
    )

    assert result.display_result == {
        "success": False,
        "result": "Collected 1 downloadable file(s) for the artifact panel.",
        "instruction": (
            "The interface displays collected artifacts automatically in the "
            "artifact panel. Do not include Markdown links, HTML links, or download "
            "URLs for collected files in your final answer."
        ),
        "count": 1,
        "artifacts": [
            {
                "path": "/workspace/数据.csv",
                "filename": "数据.csv",
                "url": "/files/data.csv",
                "size": 2,
                "content_type": "text/csv",
            }
        ],
        "error": "missing file",
    }
    assert result.llm_result.splitlines() == [
        "Collected 1 file(s).",
        "- 数据.csv · 2 bytes · text/csv",
        "Error: missing file",
        "The interface displays collected artifacts automatically in the artifact panel. "
        "Do not include Markdown links, HTML links, or download URLs for collected "
        "files in your final answer.",
    ]


@pytest.mark.anyio
async def test_artifact_result_includes_links_when_surface_hidden(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    assert await SandboxArtifactTool()._should_include_artifact_links() is False

    tool = SandboxArtifactTool(agent_id="agent-hidden")

    class _FakeQuery:
        def only(self, *_args):
            return self

        async def first(self):
            return SimpleNamespace(hide_artifact_list=True, hide_tool_calls=True)

    import app.models.agent as agent_models

    monkeypatch.setattr(
        agent_models.Agent, "filter", MagicMock(return_value=_FakeQuery())
    )
    assert await tool._should_include_artifact_links() is True

    monkeypatch.setattr(
        agent_models.Agent, "filter", MagicMock(side_effect=RuntimeError("db down"))
    )
    assert await tool._should_include_artifact_links() is False

    result = tool._result(
        success=True,
        include_links=True,
        files=[
            {
                "path": "/workspace/report.pdf",
                "filename": "report.pdf",
                "url": "/files/report.pdf",
                "size": 12,
                "content_type": "application/pdf",
            }
        ],
    )
    assert "include_links" not in result.display_result
    assert (
        result.display_result["instruction"]
        == "Use these Markdown links in your final answer."
    )
    assert "[report.pdf](/files/report.pdf)" in result.llm_result


def test_artifact_result_handles_legacy_payload_without_download_url():
    result = SandboxArtifactTool()._result(
        success=True,
        files=[
            {
                "path": "/workspace/old.txt",
                "filename": "old.txt",
                "url": None,
                "asset_ref": None,
            }
        ],
    )

    assert result.display_result["count"] == 0
    assert result.llm_result.splitlines() == [
        "Collected 1 file(s).",
        "- old.txt",
        "No downloadable links are available for these artifacts.",
    ]


@pytest.mark.anyio
async def test_file_tools_return_errors_without_submitting_unsafe_or_oversized_payloads():
    missing_session = await SandboxReadTool().execute("report.txt")
    unsafe_path = await SandboxReadTool(session_id="session-helper-coverage").execute(
        "/tmp/report.txt"
    )
    oversized_content = await SandboxWriteTool(
        session_id="session-helper-coverage"
    ).execute("report.txt", "x" * 1_000_001)
    empty_edits = await SandboxEditTool(session_id="session-helper-coverage").execute(
        "report.txt", []
    )
    oversized_edit = await SandboxEditTool(
        session_id="session-helper-coverage"
    ).execute("report.txt", [{"line": "1#0000", "new": "x" * 1_000_001}])
    invalid_start = await SandboxReadTool(session_id="session-helper-coverage").execute(
        "report.txt", start_line=0
    )
    reversed_range = await SandboxReadTool(
        session_id="session-helper-coverage"
    ).execute("report.txt", start_line=3, end_line=2)
    empty_search = await SandboxReadTool(session_id="session-helper-coverage").execute(
        "report.txt", search=""
    )

    assert missing_session == {"success": False, "error": "Sandbox session is required"}
    assert unsafe_path == {
        "success": False,
        "error": "path must stay inside /workspace",
    }
    assert oversized_content == {"success": False, "error": "content is too large"}
    assert empty_edits == {
        "success": False,
        "error": "edits must be a non-empty list",
    }
    assert oversized_edit == {
        "success": False,
        "error": "edit content is too large",
    }
    assert invalid_start == {
        "success": False,
        "error": "start_line must be at least 1",
    }
    assert reversed_range == {
        "success": False,
        "error": "end_line must be greater than or equal to start_line",
    }
    assert empty_search == {
        "success": False,
        "error": "search must not be empty",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "expected"), [(0, 1), (200_001, 200_000)])
async def test_read_tool_clamps_size_boundaries_in_submitted_payload(
    requested, expected
):
    tool = SandboxReadTool(session_id="session-helper-coverage")

    with patch(
        "app.llm.tools.sandbox_files.sandbox_gateway.submit_and_wait",
        new=AsyncMock(
            return_value=SimpleNamespace(success=True, result="content", error=None)
        ),
    ) as mock_submit:
        result = await tool.execute("report.txt", requested)

    assert result == {
        "success": True,
        "path": "/workspace/report.txt",
        "content": "content",
        "error": None,
    }
    assert mock_submit.await_args.args[0].metadata["params"] == {
        "path": "report.txt",
        "max_chars": expected,
        "start_line": 1,
        "end_line": None,
        "search": None,
        "snapshot_dir": _HASHLINE_SNAPSHOT_DIR,
    }
