"""Deterministic, LLM-free rule engine for Colsland Bot triggers.

Evaluates declarative HTTP/extract/condition/delivery rules against a
persisted ``state`` snapshot so routine price checks, API catalog diffs, and
daily hot-topic deduplication cost zero tokens.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.network_security import ensure_external_http_url_allowed
from app.core.tool_secrets import (
    decrypt_tool_secret,
    encrypt_tool_secret,
    is_envelope,
)
from app.schemas.response import BusinessError, ResponseCode

SUPPORTED_METHODS: frozenset[str] = frozenset({"GET", "POST"})
SUPPORTED_EXTRACT_MODES: frozenset[str] = frozenset(
    {"json_path", "json_list", "regex", "rss"}
)
SUPPORTED_CONDITION_TYPES: frozenset[str] = frozenset(
    {
        "changed",
        "lt",
        "lte",
        "gt",
        "gte",
        "drop_pct",
        "rise_pct",
        "list_diff",
        "dedup_new",
    }
)
SUPPORTED_DELIVERY_MODES: frozenset[str] = frozenset({"bot", "template", "agent"})
SUPPORTED_FILTER_OPS: frozenset[str] = frozenset(
    {"eq", "ne", "contains", "lt", "lte", "gt", "gte", "is_zero"}
)

SUPPORTED_TEMPLATE_VARS: dict[str, frozenset[str]] = {
    "changed": frozenset({"title", "old", "new"}),
    "lt": frozenset({"title", "old", "new", "threshold"}),
    "lte": frozenset({"title", "old", "new", "threshold"}),
    "gt": frozenset({"title", "old", "new", "threshold"}),
    "gte": frozenset({"title", "old", "new", "threshold"}),
    "drop_pct": frozenset({"title", "old", "new", "threshold", "pct_change"}),
    "rise_pct": frozenset({"title", "old", "new", "threshold", "pct_change"}),
    "list_diff": frozenset(
        {
            "title",
            "added_count",
            "removed_count",
            "changed_count",
            "added_list",
            "removed_list",
            "changed_list",
            "summary",
        }
    ),
    "dedup_new": frozenset({"title", "count", "total_new", "items_text"}),
}

DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RESPONSE_BYTES = 1_048_576
MIN_MAX_RESPONSE_BYTES = 1024
MAX_MAX_RESPONSE_BYTES = 5_000_000
DEFAULT_MAX_ITEMS = 20
DEFAULT_MAX_SEEN_IDS = 500
DEFAULT_FAIL_THRESHOLD = 3
MAX_DIFF_PREVIEW_ITEMS = 20
MAX_RULE_STATE_BYTES = 65_536
MAX_RULE_DIFF_BYTES = 32_768
MAX_RULE_SUMMARY_TITLE_CHARS = 200
MAX_RULE_SUMMARY_BODY_CHARS = 4_000

_MISSING = object()
_TEMPLATE_VAR_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
_SENSITIVE_HEADER_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
    }
)


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Normalized output of evaluating a rule against current extracted data."""

    should_emit: bool
    is_baseline: bool
    next_state: dict[str, Any]
    summary_title: str
    summary_body: str
    diff: dict[str, Any]


def _validation_error(detail: str) -> BusinessError:
    return BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        status_code=400,
        data={"detail": detail},
    )


def _validate_bool_option(
    raw: dict[str, Any], field_name: str, *, default: bool
) -> bool:
    key = field_name.rsplit(".", 1)[-1]
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise _validation_error(f"{field_name} must be a boolean")
    return value


def _check_json_storable(value: Any, *, field_name: str) -> None:
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError(f"{field_name} contains a NUL character")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError(
                f"{field_name} contains an invalid Unicode surrogate"
            ) from exc
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_json_storable(key, field_name=field_name)
            _check_json_storable(item, field_name=field_name)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_json_storable(item, field_name=field_name)


def _json_byte_size(value: Any, *, field_name: str) -> int:
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Rule output '{field_name}' must be strict JSON") from exc
    return len(encoded)


def _bound_evaluation_result(result: EvaluationResult) -> EvaluationResult:
    _check_json_storable(result.next_state, field_name="next_state")
    state_bytes = _json_byte_size(result.next_state, field_name="next_state")
    if state_bytes > MAX_RULE_STATE_BYTES:
        raise ValueError(
            f"Rule 'next_state' exceeds limit ({state_bytes} > "
            f"{MAX_RULE_STATE_BYTES} bytes)"
        )
    _check_json_storable(result.diff, field_name="diff")
    diff_bytes = _json_byte_size(result.diff, field_name="diff")
    if diff_bytes > MAX_RULE_DIFF_BYTES:
        raise ValueError(
            f"Rule 'diff' exceeds limit ({diff_bytes} > {MAX_RULE_DIFF_BYTES} bytes)"
        )
    return EvaluationResult(
        should_emit=result.should_emit,
        is_baseline=result.is_baseline,
        next_state=result.next_state,
        summary_title=result.summary_title[:MAX_RULE_SUMMARY_TITLE_CHARS],
        summary_body=result.summary_body[:MAX_RULE_SUMMARY_BODY_CHARS],
        diff=result.diff,
    )


def _to_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        dec = Decimal(str(value))
        return dec if dec.is_finite() else None
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        if "," in cleaned:
            if not _THOUSANDS_RE.match(cleaned):
                return None
            cleaned = cleaned.replace(",", "")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation:
            return None
        return dec if dec.is_finite() else None
    return None


def _values_equal(left: Any, right: Any, *, normalize_numbers: bool = True) -> bool:
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if normalize_numbers:
        dec_l = _to_decimal(left)
        dec_r = _to_decimal(right)
        if dec_l is not None and dec_r is not None:
            return dec_l == dec_r
    return left == right


def _format_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _render_template(template: str, variables: dict[str, Any]) -> str:
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            return match.group(0)
        return _format_scalar(variables[key])

    return _TEMPLATE_VAR_RE.sub(_replace, template)


def _is_sensitive_header(name: str) -> bool:
    lowered = name.strip().lower()
    return (
        lowered in _SENSITIVE_HEADER_NAMES
        or "token" in lowered
        or "secret" in lowered
        or "key" in lowered
    )


def redact_rule_config(rule_config: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``rule_config`` with sensitive HTTP headers masked.

    Also strips inapplicable ``guard.emit_on_first_run`` persisted by older
    revisions on ``list_diff`` / ``drop_pct`` / ``rise_pct`` rules so serialized
    configs stay valid on resubmission.
    """
    redacted = copy.deepcopy(rule_config or {})
    source = redacted.get("source")
    if isinstance(source, dict) and isinstance(source.get("headers"), dict):
        source["headers"] = {
            k: ("***" if _is_sensitive_header(str(k)) else v)
            for k, v in source["headers"].items()
        }
    condition = redacted.get("condition")
    guard = redacted.get("guard")
    if (
        isinstance(condition, dict)
        and isinstance(guard, dict)
        and condition.get("type") in {"list_diff", "drop_pct", "rise_pct"}
    ):
        guard.pop("emit_on_first_run", None)
    return redacted


def encrypt_rule_config(rule_config: dict[str, Any]) -> dict[str, Any]:
    """Encrypt sensitive HTTP header values at rest using ``tool_secrets``."""
    encrypted = copy.deepcopy(rule_config or {})
    source = encrypted.get("source")
    if isinstance(source, dict) and isinstance(source.get("headers"), dict):
        new_headers: dict[str, str] = {}
        for k, v in source["headers"].items():
            key = str(k)
            val = str(v)
            if _is_sensitive_header(key) and val and not is_envelope(val):
                new_headers[key] = encrypt_tool_secret(val)
            else:
                new_headers[key] = val
        source["headers"] = new_headers
    return encrypted


def decrypt_rule_config_headers(headers: dict[str, Any]) -> dict[str, str]:
    """Decrypt enveloped sensitive HTTP header values just before request execution."""
    resolved: dict[str, str] = {}
    for k, v in (headers or {}).items():
        key = str(k)
        val = str(v)
        if _is_sensitive_header(key) and is_envelope(val):
            resolved[key] = decrypt_tool_secret(val)
        else:
            resolved[key] = val
    return resolved


def _validate_filters(raw_filters: Any) -> list[dict[str, Any]]:
    if raw_filters is None:
        return []
    if not isinstance(raw_filters, list):
        raise _validation_error("condition.filters must be a list")
    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_filters):
        if not isinstance(entry, dict):
            raise _validation_error(f"condition.filters[{idx}] must be an object")
        field = str(entry.get("field") or "").strip()
        op = str(entry.get("op") or "").strip().lower()
        if not field:
            raise _validation_error(f"condition.filters[{idx}].field is required")
        if op not in SUPPORTED_FILTER_OPS:
            raise _validation_error(f"Unsupported filter op: {op}")
        if op != "is_zero" and "value" not in entry:
            raise _validation_error(f"condition.filters[{idx}].value is required")
        if op in {"lt", "lte", "gt", "gte"} and _to_decimal(entry.get("value")) is None:
            raise _validation_error(
                f"condition.filters[{idx}].value must be numeric for op={op}"
            )
        item: dict[str, Any] = {"field": field, "op": op}
        if op != "is_zero":
            item["value"] = entry["value"]
        normalized.append(item)
    return normalized


def _validate_int_range(
    raw: Any,
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise _validation_error(f"{name} must be an integer")
    if raw < minimum or raw > maximum:
        raise _validation_error(f"{name} must be between {minimum} and {maximum}")
    return raw


def _reject_unknown_keys(
    section: dict[str, Any],
    allowed: frozenset[str],
    *,
    section_name: str,
) -> None:
    unknown = sorted(set(section.keys()) - allowed)
    if unknown:
        raise _validation_error(
            f"Unknown field(s) in {section_name}: {', '.join(unknown)}. "
            f"Allowed: {', '.join(sorted(allowed))}"
        )


def validate_source_config(source: Any) -> dict[str, Any]:
    """Validate and normalize an HTTP trigger ``source`` section."""
    if not isinstance(source, dict):
        raise _validation_error("rule_config.source must be an object")
    _reject_unknown_keys(
        source,
        frozenset(
            {
                "type",
                "url",
                "method",
                "headers",
                "body",
                "timeout_seconds",
                "max_response_bytes",
            }
        ),
        section_name="rule_config.source",
    )
    source_type = str(source.get("type") or "http").strip().lower()
    if source_type != "http":
        raise _validation_error(f"Unsupported source.type: {source_type}")
    url = str(source.get("url") or "").strip()
    if not url or not url.startswith(("http://", "https://")):
        raise _validation_error("source.url must be an http:// or https:// URL")
    method = str(source.get("method") or "GET").strip().upper()
    if method not in SUPPORTED_METHODS:
        raise _validation_error(f"Unsupported source.method: {method}")
    raw_headers = source.get("headers")
    if raw_headers is None:
        raw_headers = {}
    if not isinstance(raw_headers, dict):
        raise _validation_error("source.headers must be an object")
    headers = {str(k).strip(): str(v) for k, v in raw_headers.items() if str(k).strip()}
    raw_timeout = source.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
        raise _validation_error("source.timeout_seconds must be a number")
    timeout_seconds = max(1.0, min(float(raw_timeout), MAX_TIMEOUT_SECONDS))
    max_response_bytes = _validate_int_range(
        source.get("max_response_bytes"),
        name="source.max_response_bytes",
        default=DEFAULT_MAX_RESPONSE_BYTES,
        minimum=MIN_MAX_RESPONSE_BYTES,
        maximum=MAX_MAX_RESPONSE_BYTES,
    )
    body = source.get("body")
    if body is not None and not isinstance(body, (dict, str)):
        raise _validation_error("source.body must be an object or string")
    normalized_source: dict[str, Any] = {
        "type": "http",
        "method": method,
        "url": url,
        "headers": headers,
        "timeout_seconds": timeout_seconds,
        "max_response_bytes": max_response_bytes,
    }
    if body is not None:
        normalized_source["body"] = body
    return normalized_source


def validate_rule_config(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a declarative trigger rule configuration."""
    if not isinstance(raw, dict):
        raise _validation_error("rule_config must be an object")
    _reject_unknown_keys(
        raw,
        frozenset({"source", "extract", "condition", "delivery", "guard"}),
        section_name="rule_config",
    )

    normalized_source = validate_source_config(raw.get("source"))

    extract = raw.get("extract")
    if not isinstance(extract, dict):
        raise _validation_error("rule_config.extract must be an object")
    _reject_unknown_keys(
        extract,
        frozenset({"mode", "path", "id_field", "fields", "pattern", "group"}),
        section_name="rule_config.extract",
    )
    extract_mode = str(extract.get("mode") or "json_path").strip().lower()
    if extract_mode not in SUPPORTED_EXTRACT_MODES:
        raise _validation_error(f"Unsupported extract.mode: {extract_mode}")
    normalized_extract: dict[str, Any] = {"mode": extract_mode}
    if extract_mode == "json_path":
        path = str(extract.get("path") or "").strip()
        if not path:
            raise _validation_error("extract.path is required for json_path")
        normalized_extract["path"] = path
    elif extract_mode == "json_list":
        path = str(extract.get("path") or "").strip()
        id_field = str(extract.get("id_field") or "id").strip()
        if not id_field:
            raise _validation_error("extract.id_field must not be empty")
        normalized_extract["path"] = path
        normalized_extract["id_field"] = id_field
        raw_fields = extract.get("fields")
        if raw_fields is not None:
            if not isinstance(raw_fields, dict):
                raise _validation_error("extract.fields must be an object")
            normalized_extract["fields"] = {
                str(k).strip(): str(v).strip()
                for k, v in raw_fields.items()
                if str(k).strip() and str(v).strip()
            }
    elif extract_mode == "rss":
        pass
    else:
        pattern = str(extract.get("pattern") or "")
        if not pattern:
            raise _validation_error("extract.pattern is required for regex")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise _validation_error(f"Invalid regex pattern: {exc}") from exc
        group = _validate_int_range(
            extract.get("group"),
            name="extract.group",
            default=1,
            minimum=0,
            maximum=10,
        )
        normalized_extract["pattern"] = pattern
        normalized_extract["group"] = group

    condition = raw.get("condition")
    if not isinstance(condition, dict):
        raise _validation_error("rule_config.condition must be an object")
    _reject_unknown_keys(
        condition,
        frozenset(
            {
                "type",
                "threshold",
                "edge_trigger",
                "normalize_numbers",
                "watch_fields",
                "filters",
                "max_items",
            }
        ),
        section_name="rule_config.condition",
    )
    cond_type = str(condition.get("type") or "").strip().lower()
    if cond_type not in SUPPORTED_CONDITION_TYPES:
        raise _validation_error(f"Unsupported condition.type: {cond_type}")
    if cond_type in {"list_diff", "dedup_new"} and extract_mode not in {
        "json_list",
        "rss",
    }:
        raise _validation_error(
            f"condition.type={cond_type} requires extract.mode in json_list or rss"
        )
    if cond_type not in {"list_diff", "dedup_new"} and extract_mode in {
        "json_list",
        "rss",
    }:
        raise _validation_error(
            f"extract.mode={extract_mode} requires condition.type in list_diff or dedup_new"
        )
    normalized_condition: dict[str, Any] = {"type": cond_type}
    if cond_type in {"lt", "lte", "gt", "gte", "drop_pct", "rise_pct"}:
        dec = _to_decimal(condition.get("threshold"))
        if dec is None:
            raise _validation_error(
                f"condition.threshold must be numeric for {cond_type}"
            )
        if cond_type in {"drop_pct", "rise_pct"} and dec <= 0:
            raise _validation_error(f"condition.threshold must be > 0 for {cond_type}")
        normalized_condition["threshold"] = str(dec)
    if cond_type in {"lt", "lte", "gt", "gte"}:
        normalized_condition["edge_trigger"] = _validate_bool_option(
            condition, "condition.edge_trigger", default=True
        )
    if cond_type == "changed":
        normalized_condition["normalize_numbers"] = _validate_bool_option(
            condition, "condition.normalize_numbers", default=True
        )
    if cond_type == "list_diff":
        watch_fields = condition.get("watch_fields")
        if watch_fields is not None:
            if not isinstance(watch_fields, list):
                raise _validation_error("condition.watch_fields must be a list")
            normalized_condition["watch_fields"] = [
                str(f).strip() for f in watch_fields if str(f).strip()
            ]
        normalized_condition["normalize_numbers"] = _validate_bool_option(
            condition, "condition.normalize_numbers", default=True
        )
        normalized_condition["filters"] = _validate_filters(condition.get("filters"))
    if cond_type == "dedup_new":
        normalized_condition["max_items"] = _validate_int_range(
            condition.get("max_items"),
            name="condition.max_items",
            default=DEFAULT_MAX_ITEMS,
            minimum=1,
            maximum=100,
        )
        normalized_condition["filters"] = _validate_filters(condition.get("filters"))

    raw_delivery = raw.get("delivery") or {}
    if not isinstance(raw_delivery, dict):
        raise _validation_error("rule_config.delivery must be an object")
    _reject_unknown_keys(
        raw_delivery,
        frozenset({"mode", "title_template", "body_template", "instruction"}),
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
    allowed_tpl_vars = SUPPORTED_TEMPLATE_VARS[cond_type]
    for tpl_key, max_len in (("title_template", 200), ("body_template", 4000)):
        if raw_delivery.get(tpl_key):
            tpl_text = str(raw_delivery[tpl_key])[:max_len]
            unknown_vars = sorted(
                set(_TEMPLATE_VAR_RE.findall(tpl_text)) - allowed_tpl_vars
            )
            if unknown_vars:
                raise _validation_error(
                    f"Unknown placeholder(s) in delivery.{tpl_key}: "
                    f"{', '.join(unknown_vars)}. "
                    f"Allowed for {cond_type}: {', '.join(sorted(allowed_tpl_vars))}"
                )
            normalized_delivery[tpl_key] = tpl_text
    if instruction:
        normalized_delivery["instruction"] = instruction[:4000]

    raw_guard = raw.get("guard") or {}
    if not isinstance(raw_guard, dict):
        raise _validation_error("rule_config.guard must be an object")
    _reject_unknown_keys(
        raw_guard,
        frozenset(
            {
                "emit_on_first_run",
                "fail_threshold",
                "missing_confirmations",
                "max_seen_ids",
            }
        ),
        section_name="rule_config.guard",
    )
    default_emit_first = cond_type == "dedup_new"
    emit_first_unsupported = cond_type in {
        "list_diff",
        "drop_pct",
        "rise_pct",
    }
    if "emit_on_first_run" in raw_guard and emit_first_unsupported:
        raise _validation_error(
            f"guard.emit_on_first_run is not supported for condition.type={cond_type}"
        )
    normalized_guard: dict[str, Any] = {
        "fail_threshold": _validate_int_range(
            raw_guard.get("fail_threshold"),
            name="guard.fail_threshold",
            default=DEFAULT_FAIL_THRESHOLD,
            minimum=1,
            maximum=20,
        ),
        "missing_confirmations": _validate_int_range(
            raw_guard.get("missing_confirmations"),
            name="guard.missing_confirmations",
            default=1,
            minimum=1,
            maximum=10,
        ),
        "max_seen_ids": _validate_int_range(
            raw_guard.get("max_seen_ids"),
            name="guard.max_seen_ids",
            default=DEFAULT_MAX_SEEN_IDS,
            minimum=10,
            maximum=5000,
        ),
    }
    if not emit_first_unsupported:
        normalized_guard["emit_on_first_run"] = _validate_bool_option(
            raw_guard, "guard.emit_on_first_run", default=default_emit_first
        )

    return {
        "source": normalized_source,
        "extract": normalized_extract,
        "condition": normalized_condition,
        "delivery": normalized_delivery,
        "guard": normalized_guard,
    }


def extract_dot_path(data: Any, path: str) -> Any:
    """Resolve a dot-separated path against nested dicts and lists."""
    if not path:
        return data
    current = data
    for segment in path.split("."):
        if isinstance(current, dict):
            if segment not in current:
                return _MISSING
            current = current[segment]
        elif isinstance(current, list):
            try:
                index = int(segment)
            except ValueError:
                return _MISSING
            if index < 0 or index >= len(current):
                return _MISSING
            current = current[index]
        else:
            return _MISSING
    return current


async def fetch_rule_source(
    source: dict[str, Any],
    *,
    client: Any = None,
) -> tuple[Any, str]:
    """Fetch an external HTTP rule source with SSRF checks, IP pinning, and byte limits."""
    import httpx2

    from app.services.asset_url_import import _pinned_external_request

    url = str(source["url"])
    method = str(source.get("method") or "GET").upper()
    headers = decrypt_rule_config_headers(dict(source.get("headers") or {}))
    timeout = float(source.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    max_bytes = int(source.get("max_response_bytes") or DEFAULT_MAX_RESPONSE_BYTES)
    body = source.get("body")

    async def _run_with_deadline() -> tuple[Any, str]:
        validated_url = await ensure_external_http_url_allowed(url)
        target_url = str(validated_url)
        request_headers = dict(headers)
        extensions: dict[str, Any] = {}
        pinned = _pinned_external_request(target_url, validated_url)
        if pinned is not None:
            pinned_url, host_headers, pinned_ext = pinned
            target_url = pinned_url
            for hk, hv in host_headers.items():
                # Preserve caller headers while overriding Host to match original hostname.
                request_headers = {
                    k: v for k, v in request_headers.items() if k.lower() != hk.lower()
                }
                request_headers[hk] = hv
            extensions = pinned_ext

        request_kwargs: dict[str, Any] = {
            "headers": request_headers,
            "follow_redirects": False,
        }
        if extensions:
            request_kwargs["extensions"] = extensions
        if isinstance(body, dict):
            request_kwargs["json"] = body
        elif isinstance(body, str):
            request_kwargs["content"] = body

        async def _do_request(http_client: Any) -> tuple[Any, str]:
            async with http_client.stream(method, target_url, **request_kwargs) as resp:
                if resp.status_code < 200 or resp.status_code >= 300:
                    raise RuntimeError(f"HTTP {resp.status_code} from rule source")
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise RuntimeError(
                            f"Response exceeded max_response_bytes ({max_bytes})"
                        )
                    chunks.append(chunk)
                text = b"".join(chunks).decode(
                    resp.encoding or "utf-8", errors="replace"
                )
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
                return parsed, text

        if client is not None:
            return await _do_request(client)
        async with httpx2.AsyncClient(timeout=timeout, trust_env=False) as http_client:
            return await _do_request(http_client)

    try:
        return await asyncio.wait_for(_run_with_deadline(), timeout=timeout)
    except TimeoutError as exc:
        raise RuntimeError(f"Rule source fetch exceeded {timeout}s deadline") from exc


REGEX_TIMEOUT_SECONDS = 1.5


async def extract_value_async(
    raw_json: Any,
    raw_text: str,
    extract_cfg: dict[str, Any],
    *,
    regex_timeout_seconds: float = REGEX_TIMEOUT_SECONDS,
) -> Any:
    """Async wrapper running regex extraction off the event loop with an engine timeout."""
    if extract_cfg.get("mode") == "regex":
        return await asyncio.to_thread(
            extract_value,
            raw_json,
            raw_text,
            extract_cfg,
            regex_timeout_seconds=regex_timeout_seconds,
        )
    return extract_value(raw_json, raw_text, extract_cfg)


def extract_value(
    raw_json: Any,
    raw_text: str,
    extract_cfg: dict[str, Any],
    *,
    regex_timeout_seconds: float = REGEX_TIMEOUT_SECONDS,
) -> Any:
    """Extract scalar, object, or keyed item list according to ``extract_cfg``."""
    mode = extract_cfg["mode"]
    if mode == "json_path":
        if raw_json is None:
            raise ValueError("Expected JSON response for extract.mode=json_path")
        result = extract_dot_path(raw_json, extract_cfg["path"])
        if result is _MISSING:
            raise ValueError(f"JSON path not found: {extract_cfg['path']}")
        return result

    if mode == "json_list":
        if raw_json is None:
            raise ValueError("Expected JSON response for extract.mode=json_list")
        raw_list = extract_dot_path(raw_json, extract_cfg.get("path", ""))
        if not isinstance(raw_list, list):
            raise ValueError(f"Expected list at path: {extract_cfg.get('path', '')!r}")
        id_field = extract_cfg["id_field"]
        fields_map = extract_cfg.get("fields")
        items: list[dict[str, Any]] = []
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            raw_id = extract_dot_path(entry, id_field)
            if raw_id is _MISSING or raw_id is None or str(raw_id).strip() == "":
                continue
            normalized_id = str(raw_id).strip()
            record: dict[str, Any] = {}
            if fields_map:
                for out_name, src_path in fields_map.items():
                    if out_name == "_id":
                        continue
                    val = extract_dot_path(entry, src_path)
                    record[out_name] = None if val is _MISSING else val
            else:
                for key, val in entry.items():
                    key_str = str(key)
                    if key_str == "_id":
                        continue
                    record[key_str] = val
            record["_id"] = normalized_id
            items.append(record)
        return items

    if mode == "rss":
        return _extract_rss_items(raw_text)

    import regex as _regex_lib

    try:
        match = _regex_lib.search(
            extract_cfg["pattern"],
            raw_text,
            timeout=regex_timeout_seconds,
        )
    except TimeoutError as exc:
        raise ValueError(
            f"Regex extraction timed out after {regex_timeout_seconds}s"
        ) from exc
    if match is None:
        raise ValueError("Regex pattern did not match response")
    return match.group(int(extract_cfg.get("group", 1)))


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _extract_rss_items(raw_text: str) -> list[dict[str, Any]]:
    """Parse RSS 2.0 (<item>) or Atom (<entry>) feeds safely via stdlib XML."""
    stripped = (raw_text or "").strip()
    if not stripped:
        raise ValueError("Empty RSS/Atom response")
    lowered = stripped.lower()
    if "<!entity" in lowered or "<!doctype" in lowered:
        raise ValueError("Unsupported XML declaration in RSS/Atom feed")
    try:
        root = ET.fromstring(stripped)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid RSS/Atom XML: {exc}") from exc

    items: list[dict[str, Any]] = []
    for node in root.iter():
        kind = _xml_local_name(node.tag)
        if kind not in {"item", "entry"}:
            continue
        title = ""
        link = ""
        item_id = ""
        published = ""
        summary = ""
        for child in node:
            cname = _xml_local_name(child.tag)
            text = (child.text or "").strip()
            if cname == "title" and not title:
                title = text
            elif cname == "link" and not link:
                link = text or str(child.attrib.get("href") or "").strip()
            elif cname in {"guid", "id"} and not item_id:
                item_id = text
            elif cname in {"pubdate", "published", "updated"} and not published:
                published = text
            elif cname in {"description", "summary", "content"} and not summary:
                summary = text
        resolved_id = item_id or link or title
        if not resolved_id:
            continue
        items.append(
            {
                "_id": resolved_id,
                "title": title or resolved_id,
                "url": link,
                "published": published,
                "summary": summary[:500],
            }
        )
    if not items and _xml_local_name(root.tag) not in {"rss", "feed", "rdf"}:
        raise ValueError("Response is not a valid RSS/Atom feed")
    return items


def _item_matches_filters(
    item: dict[str, Any],
    filters: list[dict[str, Any]],
) -> bool:
    for flt in filters:
        raw = extract_dot_path(item, flt["field"])
        if raw is _MISSING:
            return False
        op = flt["op"]
        if op == "is_zero":
            dec = _to_decimal(raw)
            if dec is None or dec != 0:
                return False
        elif op == "eq":
            if not _values_equal(raw, flt["value"], normalize_numbers=True):
                return False
        elif op == "ne":
            if _values_equal(raw, flt["value"], normalize_numbers=True):
                return False
        elif op == "contains":
            if str(flt["value"]).lower() not in str(raw).lower():
                return False
        else:
            dec_val = _to_decimal(raw)
            dec_target = _to_decimal(flt["value"])
            if dec_val is None or dec_target is None:
                return False
            if op == "lt" and not (dec_val < dec_target):
                return False
            if op == "lte" and not (dec_val <= dec_target):
                return False
            if op == "gt" and not (dec_val > dec_target):
                return False
            if op == "gte" and not (dec_val >= dec_target):
                return False
    return True


def _compare_threshold(value: Decimal, op: str, threshold: Decimal) -> bool:
    if op == "lt":
        return value < threshold
    if op == "lte":
        return value <= threshold
    if op == "gt":
        return value > threshold
    return value >= threshold


def _evaluate_list_diff(
    items: list[dict[str, Any]],
    prev_state: dict[str, Any],
    condition: dict[str, Any],
    guard: dict[str, Any],
    delivery: dict[str, Any],
    title: str,
) -> EvaluationResult:
    filters = condition.get("filters") or []
    filtered = [it for it in items if _item_matches_filters(it, filters)]
    watch_fields = condition.get("watch_fields")
    if watch_fields:
        projected_fields = [str(f) for f in watch_fields]
        current_map: dict[str, dict[str, Any]] = {
            it["_id"]: {k: it[k] for k in projected_fields if k in it}
            for it in filtered
        }
    else:
        current_map = {
            it["_id"]: {k: v for k, v in it.items() if k != "_id"} for it in filtered
        }
    initialized = bool(prev_state.get("initialized"))
    if not initialized:
        next_state = {
            "initialized": True,
            "items": current_map,
            "missing_counts": {},
        }
        return EvaluationResult(
            should_emit=False,
            is_baseline=True,
            next_state=next_state,
            summary_title=title,
            summary_body=f"Baseline captured ({len(current_map)} items).",
            diff={"baseline_count": len(current_map)},
        )

    prev_map: dict[str, dict[str, Any]] = dict(prev_state.get("items") or {})
    prev_missing: dict[str, int] = dict(prev_state.get("missing_counts") or {})
    missing_confirmations = int(guard.get("missing_confirmations", 1))
    normalize_numbers = bool(condition.get("normalize_numbers", True))

    added = [item_id for item_id in current_map if item_id not in prev_map]
    removed: list[str] = []
    changed: list[dict[str, Any]] = []
    next_map: dict[str, dict[str, Any]] = dict(current_map)
    next_missing: dict[str, int] = {}

    for item_id, old_fields in prev_map.items():
        if item_id not in current_map:
            count = int(prev_missing.get(item_id, 0)) + 1
            if count >= missing_confirmations:
                removed.append(item_id)
            else:
                next_map[item_id] = (
                    {k: old_fields.get(k) for k in watch_fields}
                    if watch_fields
                    else old_fields
                )
                next_missing[item_id] = count
            continue
        new_fields = current_map[item_id]
        keys = (
            watch_fields
            if watch_fields
            else sorted(set(old_fields.keys()) | set(new_fields.keys()))
        )
        field_diffs: dict[str, dict[str, Any]] = {}
        for key in keys:
            old_val = old_fields.get(key)
            new_val = new_fields.get(key)
            if not _values_equal(old_val, new_val, normalize_numbers=normalize_numbers):
                field_diffs[key] = {"old": old_val, "new": new_val}
        if field_diffs:
            changed.append({"id": item_id, "changes": field_diffs})

    should_emit = bool(added or removed or changed)
    next_state = {
        "initialized": True,
        "items": next_map,
        "missing_counts": next_missing,
    }
    diff = {
        "added": added[:MAX_DIFF_PREVIEW_ITEMS],
        "added_count": len(added),
        "removed": removed[:MAX_DIFF_PREVIEW_ITEMS],
        "removed_count": len(removed),
        "changed": changed[:MAX_DIFF_PREVIEW_ITEMS],
        "changed_count": len(changed),
    }

    lines: list[str] = []
    added_list = ", ".join(added[:MAX_DIFF_PREVIEW_ITEMS]) or "无"
    removed_list = ", ".join(removed[:MAX_DIFF_PREVIEW_ITEMS]) or "无"
    changed_list_items: list[str] = []
    if added:
        lines.append(f"Added ({len(added)}): {added_list}")
    if removed:
        lines.append(f"Removed ({len(removed)}): {removed_list}")
    if changed:
        for entry in changed[:MAX_DIFF_PREVIEW_ITEMS]:
            parts = [
                f"{k}: {v['old']} -> {v['new']}" for k, v in entry["changes"].items()
            ]
            changed_list_items.append(f"{entry['id']} ({'; '.join(parts)})")
        lines.append(f"Changed ({len(changed)}): " + ", ".join(changed_list_items))
    changed_list = ", ".join(changed_list_items) or "无"

    vars_map = {
        "title": title,
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "added_list": added_list,
        "removed_list": removed_list,
        "changed_list": changed_list,
        "summary": "\n".join(lines),
    }
    summary_title = _render_template(delivery.get("title_template") or title, vars_map)
    summary_body = _render_template(
        delivery.get("body_template") or "\n".join(lines), vars_map
    )
    return EvaluationResult(
        should_emit=should_emit,
        is_baseline=False,
        next_state=next_state,
        summary_title=summary_title,
        summary_body=summary_body,
        diff=diff,
    )


def _evaluate_dedup_new(
    items: list[dict[str, Any]],
    prev_state: dict[str, Any],
    condition: dict[str, Any],
    guard: dict[str, Any],
    delivery: dict[str, Any],
    title: str,
) -> EvaluationResult:
    filters = condition.get("filters") or []
    filtered = [it for it in items if _item_matches_filters(it, filters)]
    initialized = bool(prev_state.get("initialized"))
    seen_list: list[str] = list(prev_state.get("seen_ids") or [])
    seen_set = set(seen_list)
    max_seen = int(guard.get("max_seen_ids", DEFAULT_MAX_SEEN_IDS))
    max_items = int(condition.get("max_items", DEFAULT_MAX_ITEMS))

    new_items: list[dict[str, Any]] = []
    current_unique: list[str] = []
    current_seen: set[str] = set()
    for it in filtered:
        item_id = it["_id"]
        if item_id not in current_seen:
            current_seen.add(item_id)
            current_unique.append(item_id)
        if item_id in seen_set:
            continue
        new_items.append(it)
        seen_set.add(item_id)

    if len(current_unique) > max_seen:
        raise ValueError(
            f"Feed contains {len(current_unique)} unique items, exceeding "
            f"guard.max_seen_ids ({max_seen}); increase max_seen_ids or narrow filters"
        )
    historical = [item_id for item_id in seen_list if item_id not in current_seen]
    remaining_slots = max_seen - len(current_unique)
    kept_historical = historical[-remaining_slots:] if remaining_slots > 0 else []
    seen_list = [*kept_historical, *current_unique]

    next_state = {"initialized": True, "seen_ids": seen_list}

    if not initialized and not guard.get("emit_on_first_run", True):
        return EvaluationResult(
            should_emit=False,
            is_baseline=True,
            next_state=next_state,
            summary_title=title,
            summary_body=f"Baseline captured ({len(seen_list)} seen items).",
            diff={"baseline_count": len(seen_list)},
        )

    emitted_items = new_items[:max_items]
    diff_items = [
        {k: it[k] for k in ("_id", "title", "name", "url") if k in it}
        for it in emitted_items
    ]
    lines: list[str] = []
    for idx, it in enumerate(emitted_items, start=1):
        label = str(it.get("title") or it.get("name") or it["_id"])
        url = str(it.get("url") or "").strip()
        lines.append(f"{idx}. {label} ({url})" if url else f"{idx}. {label}")

    vars_map = {
        "title": title,
        "count": len(emitted_items),
        "total_new": len(new_items),
        "items_text": "\n".join(lines),
    }
    summary_title = _render_template(delivery.get("title_template") or title, vars_map)
    summary_body = _render_template(
        delivery.get("body_template") or "\n".join(lines), vars_map
    )
    return EvaluationResult(
        should_emit=bool(emitted_items),
        is_baseline=not initialized,
        next_state=next_state,
        summary_title=summary_title,
        summary_body=summary_body,
        diff={
            "items": diff_items,
            "count": len(emitted_items),
            "total_new": len(new_items),
        },
    )


def _evaluate_rule_unbounded(
    extracted: Any,
    prev_state: dict[str, Any] | None,
    rule_config: dict[str, Any],
    *,
    title: str,
) -> EvaluationResult:
    """Evaluate extracted data against ``prev_state`` and ``rule_config``."""
    state = dict(prev_state or {})
    condition = rule_config["condition"]
    guard = rule_config["guard"]
    delivery = rule_config["delivery"]
    cond_type = condition["type"]

    if cond_type == "list_diff":
        return _evaluate_list_diff(extracted, state, condition, guard, delivery, title)
    if cond_type == "dedup_new":
        return _evaluate_dedup_new(extracted, state, condition, guard, delivery, title)

    initialized = bool(state.get("initialized"))
    prev_value = state.get("value")

    if cond_type == "changed":
        normalize_numbers = bool(condition.get("normalize_numbers", True))
        next_state = {"initialized": True, "value": extracted}
        if not initialized and not guard.get("emit_on_first_run", False):
            return EvaluationResult(
                should_emit=False,
                is_baseline=True,
                next_state=next_state,
                summary_title=title,
                summary_body=f"Baseline captured: {_format_scalar(extracted)}",
                diff={"baseline": extracted},
            )
        changed = (not initialized) or not _values_equal(
            prev_value, extracted, normalize_numbers=normalize_numbers
        )
        vars_map = {
            "title": title,
            "old": prev_value,
            "new": extracted,
        }
        diff_payload: dict[str, Any] = {}
        if changed:
            candidate_diff = {"old": prev_value, "new": extracted}
            if (
                _json_byte_size(candidate_diff, field_name="diff")
                <= MAX_RULE_DIFF_BYTES
            ):
                diff_payload = candidate_diff
            else:
                preview_chars = 2000
                diff_payload = {
                    "old_preview": _format_scalar(prev_value)[:preview_chars],
                    "new_preview": _format_scalar(extracted)[:preview_chars],
                    "truncated": True,
                }
        return EvaluationResult(
            should_emit=changed,
            is_baseline=not initialized,
            next_state=next_state,
            summary_title=_render_template(
                delivery.get("title_template") or title, vars_map
            ),
            summary_body=_render_template(
                delivery.get("body_template")
                or f"{title}: {_format_scalar(prev_value)} -> {_format_scalar(extracted)}",
                vars_map,
            ),
            diff=diff_payload,
        )

    dec_val = _to_decimal(extracted)
    if dec_val is None:
        raise ValueError(
            f"Expected numeric value for condition {cond_type}: {extracted!r}"
        )
    threshold = Decimal(str(condition["threshold"]))

    if cond_type in {"lt", "lte", "gt", "gte"}:
        matched = _compare_threshold(dec_val, cond_type, threshold)
        prev_matched = bool(state.get("matched", False))
        edge_trigger = bool(condition.get("edge_trigger", True))
        next_state = {"initialized": True, "value": str(dec_val), "matched": matched}
        if not initialized and not guard.get("emit_on_first_run", False):
            return EvaluationResult(
                should_emit=False,
                is_baseline=True,
                next_state=next_state,
                summary_title=title,
                summary_body=f"Baseline captured: {dec_val}",
                diff={"baseline": str(dec_val), "matched": matched},
            )
        should_emit = matched and (
            not edge_trigger or not prev_matched or not initialized
        )
        vars_map = {
            "title": title,
            "old": prev_value,
            "new": str(dec_val),
            "threshold": str(threshold),
        }
        return EvaluationResult(
            should_emit=should_emit,
            is_baseline=not initialized,
            next_state=next_state,
            summary_title=_render_template(
                delivery.get("title_template") or title, vars_map
            ),
            summary_body=_render_template(
                delivery.get("body_template")
                or f"{title}: {dec_val} ({cond_type} {threshold})",
                vars_map,
            ),
            diff={
                "old": prev_value,
                "new": str(dec_val),
                "threshold": str(threshold),
                "condition": cond_type,
            },
        )

    # drop_pct / rise_pct
    next_state = {"initialized": True, "value": str(dec_val)}
    if not initialized:
        return EvaluationResult(
            should_emit=False,
            is_baseline=True,
            next_state=next_state,
            summary_title=title,
            summary_body=f"Baseline captured: {dec_val}",
            diff={"baseline": str(dec_val)},
        )
    dec_prev = _to_decimal(prev_value)
    if dec_prev is None or dec_prev == 0:
        return EvaluationResult(
            should_emit=False,
            is_baseline=False,
            next_state=next_state,
            summary_title=title,
            summary_body=f"Previous value unavailable or zero; updated to {dec_val}.",
            diff={"old": prev_value, "new": str(dec_val)},
        )
    pct_change = ((dec_val - dec_prev) / abs(dec_prev)) * Decimal("100")
    if cond_type == "drop_pct":
        should_emit = pct_change < 0 if threshold == 0 else pct_change <= -threshold
    else:
        should_emit = pct_change > 0 if threshold == 0 else pct_change >= threshold
    rounded_pct = pct_change.quantize(Decimal("0.01"))
    vars_map = {
        "title": title,
        "old": str(dec_prev),
        "new": str(dec_val),
        "pct_change": str(rounded_pct),
        "threshold": str(threshold),
    }
    return EvaluationResult(
        should_emit=should_emit,
        is_baseline=False,
        next_state=next_state,
        summary_title=_render_template(
            delivery.get("title_template") or title, vars_map
        ),
        summary_body=_render_template(
            delivery.get("body_template")
            or f"{title}: {dec_prev} -> {dec_val} ({rounded_pct}%)",
            vars_map,
        ),
        diff={
            "old": str(dec_prev),
            "new": str(dec_val),
            "pct_change": str(rounded_pct),
            "threshold": str(threshold),
        },
    )


def evaluate_rule(
    extracted: Any,
    prev_state: dict[str, Any] | None,
    rule_config: dict[str, Any],
    *,
    title: str,
) -> EvaluationResult:
    """Evaluate extracted data and enforce persisted JSON size/charset bounds."""
    return _bound_evaluation_result(
        _evaluate_rule_unbounded(extracted, prev_state, rule_config, title=title)
    )


__all__ = [
    "EvaluationResult",
    "MAX_RULE_DIFF_BYTES",
    "MAX_RULE_STATE_BYTES",
    "decrypt_rule_config_headers",
    "encrypt_rule_config",
    "evaluate_rule",
    "extract_dot_path",
    "extract_value",
    "extract_value_async",
    "fetch_rule_source",
    "redact_rule_config",
    "validate_rule_config",
    "validate_source_config",
]
