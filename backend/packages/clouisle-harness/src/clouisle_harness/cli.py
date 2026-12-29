"""Standalone command line for ``clouisle-harness``.

``run`` executes one prompt against a configured model, context strategy and
tool set inside an explicitly authorized workspace. ``resume`` imports a
verified tool result for a waiting run; the checkpoint is consumed atomically
before any later tool I/O, so a crash cannot silently replay the paused call.

Exit codes: ``0`` completed, ``2`` usage/configuration, ``3`` waiting for a
user result, ``1`` failed/stopped/limited, ``130`` interrupted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from .adapters.openai import OpenAIModelAdapter
from .context import BudgetedContextStrategy
from .engine import Harness
from .errors import ConfigurationError, HarnessError, PluginError
from .plugins import (
    GROUP_CHECKPOINTS,
    GROUP_CONTEXTS,
    GROUP_MODELS,
    GROUP_OBSERVERS,
    GROUP_TOOLS,
    ComponentIdentity,
    config_fingerprint,
    discover_entry_points,
    load_plugin,
)
from .runtime import FileCheckpointStore
from .tools.local import LocalWorkspaceProvider
from .types import (
    JsonValue,
    Message,
    ResumeInput,
    RunLimits,
    RunRequest,
    RunResult,
    RunStatus,
    ToolResult,
)

DEFAULT_MAX_ITERATIONS = 16
DEFAULT_DEADLINE_SECONDS = 120.0

EXIT_COMPLETED = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_WAITING = 3
EXIT_INTERRUPTED = 130

BUILTIN_VERSION = "0.1.0"


@dataclass(slots=True)
class ComponentConfig:
    name: str
    config: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(slots=True)
class HarnessConfig:
    model: ComponentConfig
    context: ComponentConfig
    tools: list[ComponentConfig]
    observers: list[ComponentConfig]
    checkpoint: ComponentConfig | None
    limits: RunLimits


def _fail(message: str) -> ConfigurationError:
    return ConfigurationError(message)


def _parse_component(value: object, label: str) -> ComponentConfig:
    if not isinstance(value, Mapping):
        raise _fail(f"{label} must be a table")
    unknown = set(value) - {"name", "config"}
    if unknown:
        raise _fail(f"{label} has unknown keys: {', '.join(sorted(unknown))}")
    name = value.get("name")
    if not isinstance(name, str) or not name.strip():
        raise _fail(f"{label}.name is required")
    config = value.get("config", {})
    if not isinstance(config, Mapping):
        raise _fail(f"{label}.config must be a table")
    return ComponentConfig(name=name, config=dict(config))


def _parse_list(data: Mapping[str, Any], key: str) -> list[ComponentConfig]:
    raw = data.get(key, [])
    if not isinstance(raw, list):
        raise _fail(f"{key} must be an array of tables")
    return [_parse_component(item, f"{key}[{index}]") for index, item in enumerate(raw)]


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _fail(f"{label} must be a positive integer")
    return value


def _positive_number(value: object, label: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or value <= 0
    ):
        raise _fail(f"{label} must be a positive number")
    return float(value)


def load_config(path: str | os.PathLike[str]) -> HarnessConfig:
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except OSError as exc:
        raise _fail(f"cannot read config {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise _fail(f"config {path} is not valid TOML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise _fail("config must be a TOML table")
    unknown = set(data) - {
        "model",
        "context",
        "tools",
        "observers",
        "checkpoint",
        "limits",
    }
    if unknown:
        raise _fail(f"config has unknown tables: {', '.join(sorted(unknown))}")
    if "model" not in data:
        raise _fail("[model] is required")
    model = _parse_component(data["model"], "[model]")
    context = (
        _parse_component(data["context"], "[context]")
        if "context" in data
        else ComponentConfig(name="budgeted")
    )
    checkpoint = (
        _parse_component(data["checkpoint"], "[checkpoint]")
        if "checkpoint" in data
        else None
    )
    limits_raw = data.get("limits", {})
    if not isinstance(limits_raw, Mapping):
        raise _fail("[limits] must be a table")
    allowed_limits = {
        "max_iterations",
        "deadline_seconds",
        "context_limit",
        "max_output_tokens",
    }
    unknown_limits = set(limits_raw) - allowed_limits
    if unknown_limits:
        raise _fail("[limits] has unknown keys: " + ", ".join(sorted(unknown_limits)))
    limits = RunLimits(
        max_iterations=_positive_int(
            limits_raw.get("max_iterations", DEFAULT_MAX_ITERATIONS),
            "limits.max_iterations",
        ),
        deadline_seconds=_positive_number(
            limits_raw.get("deadline_seconds", DEFAULT_DEADLINE_SECONDS),
            "limits.deadline_seconds",
        ),
        context_limit=(
            _positive_int(limits_raw["context_limit"], "limits.context_limit")
            if "context_limit" in limits_raw
            else None
        ),
        max_output_tokens=(
            _positive_int(limits_raw["max_output_tokens"], "limits.max_output_tokens")
            if "max_output_tokens" in limits_raw
            else None
        ),
    )
    return HarnessConfig(
        model=model,
        context=context,
        tools=_parse_list(data, "tools"),
        observers=_parse_list(data, "observers"),
        checkpoint=checkpoint,
        limits=limits,
    )


def _builtin_identity(
    group: str, name: str, config: Mapping[str, JsonValue]
) -> ComponentIdentity:
    return ComponentIdentity(
        group=group,
        name=name,
        distribution="clouisle-harness",
        version=BUILTIN_VERSION,
        config_fingerprint=config_fingerprint(config),
    )


def _plugin_entry_names(group: str, name: str) -> int:
    return sum(1 for item in discover_entry_points(group) if item.name == name)


def _check_builtin_conflict(group: str, name: str) -> None:
    if _plugin_entry_names(group, name):
        raise PluginError(
            f"{group} name {name!r} is declared by both a built-in and an "
            "installed plugin; rename one of them"
        )


def _build_components(
    config: HarnessConfig, workspace: Path, checkpoint_dir: str | None
) -> tuple[Any, Any, list[Any], list[Any], Any, tuple[str, ...]]:
    identities: list[ComponentIdentity] = []

    if config.model.name == "openai":
        _check_builtin_conflict(GROUP_MODELS, "openai")
        model_name = config.model.config.get("model")
        if not isinstance(model_name, str) or not model_name.strip():
            raise _fail("[model.config] model is required for the openai adapter")
        unknown = set(config.model.config) - {"model", "reasoning_effort"}
        if unknown:
            raise _fail(
                "[model.config] has unknown keys: " + ", ".join(sorted(unknown))
            )
        effort = config.model.config.get("reasoning_effort")
        if effort is not None and not isinstance(effort, str):
            raise _fail("[model.config] reasoning_effort must be a string")
        model = OpenAIModelAdapter(model=model_name, reasoning_effort=effort)
        identities.append(
            _builtin_identity(GROUP_MODELS, "openai", config.model.config)
        )
    else:
        model, identity = load_plugin(
            GROUP_MODELS, config.model.name, config.model.config
        )
        identities.append(identity)

    if config.context.name == "budgeted":
        _check_builtin_conflict(GROUP_CONTEXTS, "budgeted")
        if config.context.config:
            raise _fail("[context.config] is not used by the budgeted strategy")
        context = BudgetedContextStrategy(
            context_limit=config.limits.context_limit,
            model_max_output_tokens=config.limits.max_output_tokens,
        )
        identities.append(
            _builtin_identity(GROUP_CONTEXTS, "budgeted", config.context.config)
        )
    else:
        context, identity = load_plugin(
            GROUP_CONTEXTS, config.context.name, config.context.config
        )
        identities.append(identity)

    tools: list[Any] = []
    for component in config.tools:
        if component.name == "local_workspace":
            _check_builtin_conflict(GROUP_TOOLS, "local_workspace")
            if component.config:
                raise _fail(
                    "[[tools]] local_workspace takes its directory from --workspace"
                )
            provider = LocalWorkspaceProvider(workspace)
            tools.append(provider)
            dev, ino = provider.root_identity
            identities.append(
                _builtin_identity(
                    GROUP_TOOLS,
                    "local_workspace",
                    {
                        "workspace": str(provider.root.resolve()),
                        "dev": dev,
                        "ino": ino,
                    },
                )
            )
        else:
            tool, identity = load_plugin(GROUP_TOOLS, component.name, component.config)
            tools.append(tool)
            identities.append(identity)

    observers: list[Any] = []
    for component in config.observers:
        observer, identity = load_plugin(
            GROUP_OBSERVERS, component.name, component.config
        )
        observers.append(observer)
        identities.append(identity)

    checkpoint_component = config.checkpoint
    if checkpoint_component is None and checkpoint_dir:
        checkpoint_component = ComponentConfig(name="file")
    store = None
    if checkpoint_component is not None:
        if checkpoint_component.name == "file":
            _check_builtin_conflict(GROUP_CHECKPOINTS, "file")
            if checkpoint_component.config:
                raise _fail("[checkpoint.config] is not used; pass --checkpoint-dir")
            if not checkpoint_dir:
                raise _fail("--checkpoint-dir is required for the file store")
            store = FileCheckpointStore(checkpoint_dir)
            identities.append(
                _builtin_identity(
                    GROUP_CHECKPOINTS, "file", checkpoint_component.config
                )
            )
        else:
            store, identity = load_plugin(
                GROUP_CHECKPOINTS,
                checkpoint_component.name,
                checkpoint_component.config,
            )
            identities.append(identity)

    plugin_ids = tuple(identity.as_plugin_id() for identity in identities)
    return model, context, tools, observers, store, plugin_ids


def _build_harness(
    config: HarnessConfig,
    *,
    workspace: Path,
    checkpoint_dir: str | None,
) -> tuple[Harness, tuple[str, ...]]:
    model, context, tools, observers, store, plugin_ids = _build_components(
        config, workspace, checkpoint_dir
    )
    return (
        Harness(
            model,
            tools,
            context,
            observers=observers,
            checkpoint_store=store,
        ),
        plugin_ids,
    )


def _print_result(result: RunResult) -> int:
    if result.status == RunStatus.COMPLETED:
        sys.stdout.write(result.content)
        if result.content and not result.content.endswith("\n"):
            sys.stdout.write("\n")
        return EXIT_COMPLETED
    if result.status == RunStatus.WAITING:
        checkpoint = result.checkpoint
        if checkpoint is None:
            print("run is waiting without a checkpoint", file=sys.stderr)
            return EXIT_FAILED
        print(
            f"waiting: run_id={checkpoint.run_id} "
            f"tool_call_id={checkpoint.pending_tool_call.id}",
            file=sys.stderr,
        )
        return EXIT_WAITING
    reason = result.status.value
    print(f"run ended: {reason}", file=sys.stderr)
    if result.content:
        print(result.content, file=sys.stderr)
    return EXIT_FAILED


def _parse_result_file(path: str | os.PathLike[str]) -> ToolResult:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _fail(f"cannot read result file {path}: {exc}") from exc
    if not isinstance(data, Mapping):
        raise _fail("result file must contain a JSON object")
    unknown = set(data) - {"model_content", "is_error"}
    if unknown:
        raise _fail("result file has unknown keys: " + ", ".join(sorted(unknown)))
    content = data.get("model_content")
    if not isinstance(content, str):
        raise _fail("result file model_content must be a string")
    is_error = data.get("is_error", False)
    if not isinstance(is_error, bool):
        raise _fail("result file is_error must be a boolean")
    return ToolResult(model_content=content, is_error=is_error)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", required=True, help="TOML configuration file")
    parser.add_argument("--workspace", required=True, help="authorized workspace")
    parser.add_argument(
        "--checkpoint-dir", default=None, help="local checkpoint directory"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clouisle-harness")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="execute one prompt")
    _add_common(run)
    run.add_argument("--prompt", required=True, help="user instruction")
    resume = sub.add_parser("resume", help="resume a waiting run")
    _add_common(resume)
    resume.add_argument("--run-id", required=True)
    resume.add_argument("--tool-call-id", required=True)
    resume.add_argument("--result-json", required=True)
    return parser


def _close_providers(providers: Sequence[Any]) -> None:
    for provider in providers:
        close = getattr(provider, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


async def _run_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    workspace = Path(args.workspace).expanduser().resolve()
    harness, plugin_ids = _build_harness(
        config, workspace=workspace, checkpoint_dir=args.checkpoint_dir
    )
    try:
        request = RunRequest(
            run_id=str(uuid4()),
            messages=[Message(role="user", content=args.prompt)],
            limits=config.limits,
            streaming=True,
            plugin_ids=plugin_ids,
        )
        result = await harness.run(request)
    finally:
        _close_providers(harness.tool_providers)
    if result.status == RunStatus.WAITING and harness.checkpoint_store is None:
        print(
            "run paused without a checkpoint store; pass --checkpoint-dir to "
            "make waits resumable",
            file=sys.stderr,
        )
        return EXIT_FAILED
    return _print_result(result)


async def _resume_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    workspace = Path(args.workspace).expanduser().resolve()
    harness, plugin_ids = _build_harness(
        config, workspace=workspace, checkpoint_dir=args.checkpoint_dir
    )
    try:
        if harness.checkpoint_store is None:
            raise _fail(
                "--checkpoint-dir or a [checkpoint] plugin is required to resume "
                "across processes"
            )
        result_input = _parse_result_file(args.result_json)
        request = RunRequest(
            run_id=args.run_id,
            messages=[],
            limits=config.limits,
            streaming=True,
            plugin_ids=plugin_ids,
        )
        result = await harness.run(
            request,
            resume=ResumeInput(
                tool_call_id=args.tool_call_id,
                result=result_input,
            ),
        )
    finally:
        _close_providers(harness.tool_providers)
    return _print_result(result)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return asyncio.run(_run_command(args))
        return asyncio.run(_resume_command(args))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except PluginError as exc:
        print(f"plugin error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except HarnessError as exc:
        print(f"harness error: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except Exception as exc:  # pragma: no cover - provider/runtime failure
        print(f"run failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover - module entry
    raise SystemExit(main())
