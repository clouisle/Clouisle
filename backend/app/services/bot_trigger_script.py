"""Sandboxed Python / JavaScript script evaluator for Colsland Bot triggers.

Reuses Clouisle's existing ``SandboxGateway`` snippet runtime and fail-closed
``SandboxEgressProxy`` isolation.  When ``source`` is supplied, the host
performs the SSRF-validated HTTP fetch (decrypting sensitive headers only in
host memory) and passes the body to the offline sandbox via ``params.response``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.sandbox_network_policy import (
    SandboxNetworkPolicyError,
    normalize_sandbox_network_allowlist,
)
from app.services.bot_trigger_rules import (
    DEFAULT_FAIL_THRESHOLD,
    SUPPORTED_DELIVERY_MODES,
    EvaluationResult,
    _check_json_storable,
    _reject_unknown_keys,
    _validate_int_range,
    _validation_error,
    fetch_rule_source,
    validate_source_config,
)
from app.services.sandbox.gateway import sandbox_gateway
from app.services.sandbox.models import SandboxJob, SandboxJobSource, SandboxLimits

SUPPORTED_SCRIPT_LANGUAGES: frozenset[str] = frozenset({"python", "javascript"})
_LANGUAGE_ALIASES: dict[str, str] = {
    "py": "python",
    "python3": "python",
    "js": "javascript",
    "node": "javascript",
}
SUPPORTED_NETWORK_MODES: frozenset[str] = frozenset({"none", "allowlist"})

DEFAULT_SCRIPT_TIMEOUT_SECONDS = 10
MAX_SCRIPT_TIMEOUT_SECONDS = 600
DEFAULT_MAX_SCRIPT_CODE_CHARS = 10_000
MAX_SCRIPT_STATE_BYTES = 65_536
MAX_SCRIPT_DIFF_BYTES = 32_768
MAX_SCRIPT_SUMMARY_TITLE_CHARS = 200
MAX_SCRIPT_SUMMARY_BODY_CHARS = 4_000
MAX_SCRIPT_RESPONSE_TEXT_CHARS = 512_000


def _json_byte_size(value: Any, *, field_name: str) -> int:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Script output '{field_name}' must be strict JSON") from exc
    return len(encoded)


def validate_script_config(
    raw: dict[str, Any],
    *,
    max_code_chars: int = DEFAULT_MAX_SCRIPT_CODE_CHARS,
    default_timeout_seconds: int = DEFAULT_SCRIPT_TIMEOUT_SECONDS,
    allow_network: bool = False,
) -> dict[str, Any]:
    """Validate and normalize a ``kind='script'`` trigger configuration."""
    if not isinstance(raw, dict):
        raise _validation_error("rule_config must be an object")
    _reject_unknown_keys(
        raw,
        frozenset({"source", "script", "delivery", "guard"}),
        section_name="rule_config",
    )

    normalized_source: dict[str, Any] | None = None
    if raw.get("source") is not None:
        normalized_source = validate_source_config(raw["source"])

    script = raw.get("script")
    if not isinstance(script, dict):
        raise _validation_error("rule_config.script must be an object")
    _reject_unknown_keys(
        script,
        frozenset(
            {"language", "code", "network_mode", "allowed_hosts", "timeout_seconds"}
        ),
        section_name="rule_config.script",
    )

    raw_lang = str(script.get("language") or "python").strip().lower()
    language = _LANGUAGE_ALIASES.get(raw_lang, raw_lang)
    if language not in SUPPORTED_SCRIPT_LANGUAGES:
        raise _validation_error(
            f"Unsupported script.language: {raw_lang}. Allowed: javascript, python"
        )

    raw_code = script.get("code")
    if not isinstance(raw_code, str) or not raw_code.strip():
        raise _validation_error("script.code must be a non-empty string")
    code_chars = len(raw_code)
    if code_chars > max_code_chars:
        raise _validation_error(
            f"script.code exceeds maximum length ({code_chars} > {max_code_chars} characters)"
        )

    network_mode = str(script.get("network_mode") or "none").strip().lower()
    if network_mode not in SUPPORTED_NETWORK_MODES:
        raise _validation_error(
            f"Unsupported script.network_mode: {network_mode}. Allowed: allowlist, none"
        )

    allowed_hosts: list[str] = []
    if network_mode == "allowlist":
        if not allow_network:
            raise _validation_error(
                "Direct outbound network access for watch trigger scripts is disabled by administrator policy"
            )
        raw_hosts = script.get("allowed_hosts")
        if not raw_hosts:
            raise _validation_error(
                "script.allowed_hosts must be a non-empty list when network_mode=allowlist"
            )
        try:
            allowed_hosts = normalize_sandbox_network_allowlist(raw_hosts)
        except SandboxNetworkPolicyError as exc:
            raise _validation_error(f"Invalid script.allowed_hosts: {exc}") from exc
    elif script.get("allowed_hosts"):
        raise _validation_error(
            "script.allowed_hosts is only valid when script.network_mode=allowlist"
        )

    timeout_default = max(
        1, min(int(default_timeout_seconds), MAX_SCRIPT_TIMEOUT_SECONDS)
    )
    timeout_seconds = _validate_int_range(
        script.get("timeout_seconds"),
        name="script.timeout_seconds",
        default=timeout_default,
        minimum=1,
        maximum=MAX_SCRIPT_TIMEOUT_SECONDS,
    )

    normalized_script: dict[str, Any] = {
        "language": language,
        "code": raw_code,
        "network_mode": network_mode,
        "timeout_seconds": timeout_seconds,
    }
    if allowed_hosts:
        normalized_script["allowed_hosts"] = allowed_hosts

    raw_delivery = raw.get("delivery") or {}
    if not isinstance(raw_delivery, dict):
        raise _validation_error("rule_config.delivery must be an object")
    _reject_unknown_keys(
        raw_delivery,
        frozenset({"mode", "instruction"}),
        section_name="rule_config.delivery",
    )
    delivery_mode = str(raw_delivery.get("mode") or "bot").strip().lower()
    if delivery_mode not in SUPPORTED_DELIVERY_MODES:
        raise _validation_error(f"Unsupported delivery.mode: {delivery_mode}")
    instruction = str(raw_delivery.get("instruction") or "").strip()
    if delivery_mode == "agent" and not instruction:
        raise _validation_error(
            "delivery.instruction is required when delivery.mode=agent"
        )
    normalized_delivery: dict[str, Any] = {"mode": delivery_mode}
    if instruction:
        normalized_delivery["instruction"] = instruction[:4000]

    raw_guard = raw.get("guard") or {}
    if not isinstance(raw_guard, dict):
        raise _validation_error("rule_config.guard must be an object")
    _reject_unknown_keys(
        raw_guard,
        frozenset({"fail_threshold"}),
        section_name="rule_config.guard",
    )
    normalized_guard = {
        "fail_threshold": _validate_int_range(
            raw_guard.get("fail_threshold"),
            name="guard.fail_threshold",
            default=DEFAULT_FAIL_THRESHOLD,
            minimum=1,
            maximum=20,
        )
    }

    result: dict[str, Any] = {
        "script": normalized_script,
        "delivery": normalized_delivery,
        "guard": normalized_guard,
    }
    if normalized_source is not None:
        result["source"] = normalized_source
    return result


def validate_script_output(
    raw_result: Any,
    *,
    title: str,
    delivery_mode: str = "bot",
) -> EvaluationResult:
    """Strictly validate the JSON object returned by a watch trigger script."""
    if not isinstance(raw_result, dict):
        raise ValueError(
            f"Script must return a JSON object, got {type(raw_result).__name__}"
        )

    should_emit = raw_result.get("should_emit")
    if not isinstance(should_emit, bool):
        raise ValueError("Script return value 'should_emit' must be a boolean")

    next_state = raw_result.get("next_state", {})
    if not isinstance(next_state, dict):
        raise ValueError("Script return value 'next_state' must be an object")
    _check_json_storable(next_state, field_name="next_state")
    state_bytes = _json_byte_size(next_state, field_name="next_state")
    if state_bytes > MAX_SCRIPT_STATE_BYTES:
        raise ValueError(
            f"Script 'next_state' exceeds limit ({state_bytes} > {MAX_SCRIPT_STATE_BYTES} bytes)"
        )

    diff = raw_result.get("diff", {})
    if diff is None:
        diff = {}
    if not isinstance(diff, dict):
        raise ValueError("Script return value 'diff' must be an object")
    _check_json_storable(diff, field_name="diff")
    diff_bytes = _json_byte_size(diff, field_name="diff")
    if diff_bytes > MAX_SCRIPT_DIFF_BYTES:
        raise ValueError(
            f"Script 'diff' exceeds limit ({diff_bytes} > {MAX_SCRIPT_DIFF_BYTES} bytes)"
        )

    raw_title = raw_result.get("summary_title")
    if raw_title is None:
        summary_title = title[:MAX_SCRIPT_SUMMARY_TITLE_CHARS]
    elif isinstance(raw_title, str):
        summary_title = raw_title[:MAX_SCRIPT_SUMMARY_TITLE_CHARS]
    else:
        raise ValueError("Script return value 'summary_title' must be a string")

    raw_body = raw_result.get("summary_body")
    if raw_body is None:
        summary_body = ""
    elif isinstance(raw_body, str):
        summary_body = raw_body[:MAX_SCRIPT_SUMMARY_BODY_CHARS]
    else:
        raise ValueError("Script return value 'summary_body' must be a string")

    _check_json_storable(summary_title, field_name="summary_title")
    _check_json_storable(summary_body, field_name="summary_body")

    if should_emit and not summary_body.strip() and delivery_mode != "agent":
        if summary_title.strip():
            summary_body = summary_title.strip()[:MAX_SCRIPT_SUMMARY_BODY_CHARS]
        elif diff:
            summary_body = json.dumps(diff, ensure_ascii=False)[
                :MAX_SCRIPT_SUMMARY_BODY_CHARS
            ]
        else:
            raise ValueError(
                "Emitting script result for bot/template delivery requires non-empty summary_body or diff"
            )

    raw_baseline = raw_result.get("is_baseline", False)
    if not isinstance(raw_baseline, bool):
        raise ValueError("Script return value 'is_baseline' must be a boolean")
    is_baseline = raw_baseline
    return EvaluationResult(
        should_emit=should_emit,
        is_baseline=is_baseline,
        next_state=next_state,
        summary_title=summary_title,
        summary_body=summary_body,
        diff=diff,
    )


async def execute_script_trigger(
    rule_config: dict[str, Any],
    prev_state: dict[str, Any] | None,
    *,
    title: str,
    trigger_id: UUID | None = None,
    run_count: int = 0,
    allow_network: bool = False,
    default_timeout_seconds: int = DEFAULT_SCRIPT_TIMEOUT_SECONDS,
    current: datetime | None = None,
    gateway: Any = None,
) -> EvaluationResult:
    """Optionally fetch ``source`` on the host, then run the script in the sandbox."""
    script_cfg = rule_config.get("script")
    if not isinstance(script_cfg, dict):
        raise ValueError("Missing rule_config.script")

    network_mode = str(script_cfg.get("network_mode") or "none").strip().lower()
    if network_mode == "allowlist" and not allow_network:
        raise RuntimeError(
            "Direct outbound network access for watch trigger scripts is "
            "disabled by administrator policy"
        )

    response_payload: dict[str, Any] | None = None
    source_cfg = rule_config.get("source")
    if isinstance(source_cfg, dict):
        # Host fetches HTTP with SSRF enforcement and decrypts sensitive headers
        # strictly in host memory; neither headers nor credentials enter params.
        raw_json, raw_text = await fetch_rule_source(source_cfg)
        if raw_json is not None:
            try:
                encoded_json = json.dumps(raw_json, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError):
                encoded_json = None
            if (
                encoded_json is None
                or len(encoded_json) > MAX_SCRIPT_RESPONSE_TEXT_CHARS
            ):
                raw_json = None
        response_payload = {
            "json": raw_json,
            "text": (raw_text or "")[:MAX_SCRIPT_RESPONSE_TEXT_CHARS],
        }

    now_ts = (current or datetime.now(UTC)).astimezone(UTC)
    params: dict[str, Any] = {
        "state": dict(prev_state or {}),
        "response": response_payload,
        "meta": {
            "trigger_id": str(trigger_id) if trigger_id is not None else "",
            "title": title,
            "now_utc": now_ts.isoformat(),
            "run_count": int(run_count),
        },
    }

    timeout_default = max(
        1, min(int(default_timeout_seconds), MAX_SCRIPT_TIMEOUT_SECONDS)
    )
    timeout_seconds = float(
        max(
            1,
            min(
                int(script_cfg.get("timeout_seconds") or timeout_default),
                MAX_SCRIPT_TIMEOUT_SECONDS,
            ),
        )
    )
    language = str(script_cfg["language"])
    metadata: dict[str, Any] = {
        "params": params,
        "network_mode": network_mode,
        "allowed_hosts": list(script_cfg.get("allowed_hosts") or []),
    }
    if trigger_id is not None:
        metadata["trigger_id"] = str(trigger_id)

    job = SandboxJob(
        source=SandboxJobSource.TRIGGER,
        language=language,
        code=str(script_cfg["code"]),
        command=[language],
        limits=SandboxLimits(
            timeout_seconds=timeout_seconds,
            disk_mb=64,
            # Size stdout to hold worst-case \uXXXX-escaped JSON for 64 KiB state + 32 KiB diff.
            max_stdout_kb=768,
            max_stderr_kb=128,
        ),
        metadata=metadata,
    )

    gw = gateway or sandbox_gateway
    job_id = await gw.submit(job)
    result = await gw.await_result(job_id, timeout_seconds=timeout_seconds + 10.0)
    if not result.success:
        error_msg = result.error or result.stderr or "Script trigger execution failed"
        raise RuntimeError(str(error_msg)[:500])

    delivery_mode = str((rule_config.get("delivery") or {}).get("mode") or "bot")
    return validate_script_output(
        result.result, title=title, delivery_mode=delivery_mode
    )


__all__ = [
    "DEFAULT_MAX_SCRIPT_CODE_CHARS",
    "DEFAULT_SCRIPT_TIMEOUT_SECONDS",
    "MAX_SCRIPT_DIFF_BYTES",
    "MAX_SCRIPT_RESPONSE_TEXT_CHARS",
    "MAX_SCRIPT_STATE_BYTES",
    "MAX_SCRIPT_TIMEOUT_SECONDS",
    "SUPPORTED_NETWORK_MODES",
    "SUPPORTED_SCRIPT_LANGUAGES",
    "execute_script_trigger",
    "validate_script_config",
    "validate_script_output",
]
