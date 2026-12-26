"""Static Skill execution helpers.

Standard Skills are instructions plus bundled files. The executor stages the
package into the session workspace (see ``sandbox.skill_sync``) and hands the
model the SKILL.md body with a file inventory; the model then runs scripts and
reads references with the sandbox tools it already has.
"""

from __future__ import annotations

import json
from typing import Any

from app.models.skill import Skill
from app.schemas.response import BusinessError, ResponseCode
from app.services.sandbox.models import (
    SandboxArtifact,
    SandboxTaskStatus,
)
from app.services.sandbox.skill_sync import SkillWorkspaceSync
from app.utils.tool_output import ToolExecutionResult

_MAX_LISTED_FILES = 200


class SkillExecutionResult:
    def __init__(
        self,
        *,
        success: bool,
        result: Any = None,
        error: str | None = None,
        stdout: str = "",
        stderr: str = "",
        artifacts: list[SandboxArtifact] | None = None,
        duration_ms: int | None = None,
        status: SandboxTaskStatus | None = None,
    ) -> None:
        self.success = success
        self.result = result
        self.error = error
        self.stdout = stdout
        self.stderr = stderr
        self.artifacts = artifacts or []
        self.duration_ms = duration_ms
        self.status = status

    def to_dict(self) -> dict[str, Any]:
        if (
            isinstance(self.result, dict)
            and self.result.get("type") == "skill_instructions"
        ):
            raw_skill = self.result.get("skill")
            skill = raw_skill if isinstance(raw_skill, dict) else {}
            display_skill = {
                key: skill.get(key)
                for key in (
                    "id",
                    "name",
                    "display_name",
                    "description",
                    "version",
                    "package_path",
                    "package_hash",
                )
                if skill.get(key) is not None
            }
            return {
                "success": self.success,
                "result": {
                    "type": "skill_instructions",
                    "skill": display_skill,
                    "skill_root": self.result.get("skill_root"),
                    "file_count": self.result.get("file_count", 0),
                    "files_staged": self.result.get("files_staged", False),
                    "status": self.result.get("status") or "loaded",
                },
                "error": self.error,
                "artifacts": [],
                "duration_ms": self.duration_ms,
                "status": self.status.value if self.status else None,
            }

        return {
            "success": self.success,
            "result": self.result,
            "error": self.error,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "artifacts": [
                artifact.model_dump(mode="json") for artifact in self.artifacts
            ],
            "duration_ms": self.duration_ms,
            "status": self.status.value if self.status else None,
        }

    def to_llm_payload(self) -> str:
        payload = {
            "success": self.success,
            "result": self.result,
            "error": self.error,
            "artifact_count": len(self.artifacts),
            "duration_ms": self.duration_ms,
            "status": self.status.value if self.status else None,
        }

        if self.artifacts:
            payload["artifacts"] = [
                {
                    "path": a.path,
                    "url": a.url,
                    "filename": a.filename,
                    "size": a.size,
                    "content_type": a.content_type,
                }
                for a in self.artifacts
            ]

        if self.stdout:
            payload["stdout_summary"] = self.stdout[-2000:]
        if self.stderr:
            payload["stderr_summary"] = self.stderr[-2000:]
        return json.dumps(payload, ensure_ascii=False)

    def to_chat_payload(self) -> ToolExecutionResult:
        return ToolExecutionResult(
            display_result=self.to_dict(),
            llm_result=self.to_llm_payload(),
        )


class SkillExecutor:
    """Stages Skill packages for the model and renders their instructions."""

    @staticmethod
    def validate_arguments(skill: Skill, arguments: dict[str, Any]) -> None:
        schema = skill.input_schema or {"type": "object", "properties": {}}
        properties = schema.get("properties") or {}
        required = schema.get("required") or []

        if not isinstance(arguments, dict):
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="skill_argument_validation_failed",
            )

        for key in required:
            if key not in arguments:
                raise BusinessError(
                    code=ResponseCode.BAD_REQUEST,
                    msg_key="skill_argument_validation_failed",
                    data={"path": [key], "message": "required"},
                )

        for key, value in arguments.items():
            expected = properties.get(key, {}).get("type")
            if expected and not SkillExecutor._matches_json_type(value, expected):
                raise BusinessError(
                    code=ResponseCode.BAD_REQUEST,
                    msg_key="skill_argument_validation_failed",
                    data={"path": [key], "message": f"expected {expected}"},
                )

    @staticmethod
    def _matches_json_type(value: Any, expected: str | list[str]) -> bool:
        expected_types = expected if isinstance(expected, list) else [expected]
        for expected_type in expected_types:
            if expected_type == "string" and isinstance(value, str):
                return True
            if (
                expected_type == "integer"
                and isinstance(value, int)
                and not isinstance(value, bool)
            ):
                return True
            if (
                expected_type == "number"
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                return True
            if expected_type == "boolean" and isinstance(value, bool):
                return True
            if expected_type == "array" and isinstance(value, list):
                return True
            if expected_type == "object" and isinstance(value, dict):
                return True
            if expected_type == "null" and value is None:
                return True
        return False

    @staticmethod
    async def execute(
        *,
        skill: Skill,
        arguments: dict[str, Any],
        config: dict[str, Any] | None = None,
        tenant_id: str | None = None,
        session_id: str | None = None,
        agent_id: str | None = None,
    ) -> SkillExecutionResult:
        SkillExecutor.validate_arguments(skill, arguments)
        merged_config = dict(skill.default_config or {})
        merged_config.update(config or {})

        if session_id:
            await SkillWorkspaceSync.ensure_skills(
                session_id=session_id,
                skills=[skill],
                team_id=tenant_id,
                agent_id=agent_id,
            )

        return SkillExecutor.build_instruction_result(
            skill=skill,
            arguments=arguments,
            config=merged_config,
            skill_root=SkillWorkspaceSync.skill_root(skill),
            # Legacy rows imported before package files existed have nothing to
            # stage; reporting them as staged would point the model at a
            # directory that was never created.
            staged=bool(session_id and SkillWorkspaceSync.skill_files(skill)),
        )

    @staticmethod
    def build_instruction_result(
        *,
        skill: Skill,
        arguments: dict[str, Any],
        config: dict[str, Any],
        skill_root: str,
        staged: bool = True,
    ) -> SkillExecutionResult:
        instructions = skill.instructions or skill.skill_md or ""
        return SkillExecutionResult(
            success=True,
            result={
                "type": "skill_instructions",
                "skill": {
                    "id": str(skill.id),
                    "name": skill.name,
                    "display_name": skill.display_name,
                    "description": skill.description,
                    "version": skill.version,
                    "package_path": skill.package_path,
                    "package_hash": skill.package_hash,
                },
                "instructions": instructions,
                "arguments": arguments,
                "config": config,
                "skill_root": skill_root,
                "files": SkillExecutor.listed_files(skill),
                "file_count": (skill.package_manifest or {}).get("file_count", 0),
                "files_staged": staged,
                "allowed_tools": SkillExecutor.allowed_tools(skill),
                "artifact_guidance": (
                    "If this Skill creates user-facing files, keep them under /workspace/output. "
                    "When writing Python or Node scripts, prefer relative output paths such as "
                    "output/report.docx or derive paths from the working directory instead of "
                    "hardcoding /workspace/... inside the script. Verify the final paths with bash "
                    "commands such as ls/find/file, then call the artifact tool to "
                    "publish them; the interface artifact panel displays collected files "
                    "automatically, so do not include Markdown links or download URLs "
                    "for them in your final answer."
                ),
                "status": "loaded",
            },
            status=SandboxTaskStatus.COMPLETED,
        )

    @staticmethod
    def listed_files(skill: Skill) -> list[dict[str, Any]]:
        """Bundled file inventory the model reads before choosing a script."""
        manifest_files = (skill.package_manifest or {}).get("files")
        if not isinstance(manifest_files, list):
            return []
        listed: list[dict[str, Any]] = []
        for item in manifest_files[:_MAX_LISTED_FILES]:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            if not isinstance(path, str):
                continue
            size = item.get("size")
            listed.append(
                {"path": path, "size": size if isinstance(size, int) else None}
            )
        return listed

    @staticmethod
    def allowed_tools(skill: Skill) -> list[str] | None:
        from app.services.skill import SkillService

        return SkillService.parse_allowed_tools(skill)
