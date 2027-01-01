"""Unit tests for the deterministic LLM-free Bot trigger rule engine."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.schemas.response import BusinessError
from app.services import bot_trigger_rules as rules


class _FakeStreamResponse:
    def __init__(
        self,
        body: bytes,
        *,
        status_code: int = 200,
        encoding: str | None = "utf-8",
        chunk_size: int | None = None,
    ):
        self._body = body
        self.status_code = status_code
        self.encoding = encoding
        self._chunk_size = chunk_size or max(1, len(body))

    async def aiter_bytes(self):
        for i in range(0, len(self._body), self._chunk_size):
            yield self._body[i : i + self._chunk_size]


class _FakeHttpClient:
    def __init__(self, response: _FakeStreamResponse):
        self._response = response
        self.calls: list[tuple[tuple, dict]] = []

    @asynccontextmanager
    async def stream(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        yield self._response


def test_validate_rule_config_normalizes_defaults_and_rejects_bad_inputs():
    cfg = rules.validate_rule_config(
        {
            "source": {
                "url": "https://api.example.com/price",
                "headers": {"X-Test": "1", " ": "x"},
            },
            "extract": {"mode": "json_path", "path": "data.price"},
            "condition": {"type": "lt", "threshold": "100.5"},
        }
    )
    assert cfg["source"]["method"] == "GET"
    assert cfg["source"]["headers"] == {"X-Test": "1"}
    assert cfg["condition"]["edge_trigger"] is True
    assert cfg["delivery"]["mode"] == "bot"
    assert cfg["guard"]["emit_on_first_run"] is False
    assert cfg["guard"]["fail_threshold"] == 3

    def _base() -> dict:
        return {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_path", "path": "x"},
            "condition": {"type": "changed"},
        }

    def _base_list() -> dict:
        return {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_list", "id_field": "id"},
            "condition": {"type": "list_diff"},
        }

    invalid_cases: list[tuple[object, str]] = [
        ("not-a-dict", "rule_config must be an object"),
        ({**_base(), "source": "bad"}, "rule_config.source must be an object"),
        (
            {**_base(), "source": {"type": "ftp", "url": "https://a.com"}},
            "Unsupported source.type",
        ),
        (
            {**_base(), "source": {"url": "ftp://a.com"}},
            "source.url must be an http:// or https:// URL",
        ),
        (
            {**_base(), "source": {"url": "https://a.com", "method": "DELETE"}},
            "Unsupported source.method",
        ),
        (
            {**_base(), "source": {"url": "https://a.com", "headers": []}},
            "source.headers must be an object",
        ),
        (
            {**_base(), "source": {"url": "https://a.com", "timeout_seconds": True}},
            "source.timeout_seconds must be a number",
        ),
        (
            {**_base(), "source": {"url": "https://a.com", "max_response_bytes": 10}},
            "source.max_response_bytes",
        ),
        (
            {
                **_base(),
                "source": {"url": "https://a.com", "max_response_bytes": "big"},
            },
            "source.max_response_bytes",
        ),
        (
            {**_base(), "source": {"url": "https://a.com", "body": [1, 2]}},
            "source.body must be an object or string",
        ),
        ({**_base(), "extract": "bad"}, "rule_config.extract must be an object"),
        (
            {**_base(), "extract": {"mode": "xml"}},
            "Unsupported extract.mode",
        ),
        (
            {**_base(), "extract": {"mode": "json_path"}},
            "extract.path is required",
        ),
        (
            {
                **_base_list(),
                "extract": {"mode": "json_list", "id_field": " "},
            },
            "extract.id_field must not be empty",
        ),
        (
            {
                **_base_list(),
                "extract": {"mode": "json_list", "id_field": "id", "fields": []},
            },
            "extract.fields must be an object",
        ),
        ({**_base(), "extract": {"mode": "regex"}}, "extract.pattern is required"),
        (
            {**_base(), "extract": {"mode": "regex", "pattern": "[unclosed"}},
            "Invalid regex pattern",
        ),
        ({**_base(), "condition": "bad"}, "rule_config.condition must be an object"),
        ({**_base(), "condition": {"type": "nope"}}, "Unsupported condition.type"),
        ({**_base(), "condition": {"type": "list_diff"}}, "list_diff"),
        ({**_base_list(), "condition": {"type": "changed"}}, "list_diff or dedup_new"),
        (
            {**_base(), "condition": {"type": "lt", "threshold": "abc"}},
            "condition.threshold",
        ),
        (
            {**_base(), "condition": {"type": "drop_pct", "threshold": -5}},
            "condition.threshold",
        ),
        (
            {**_base(), "condition": {"type": "drop_pct", "threshold": 0}},
            "condition.threshold must be > 0",
        ),
        (
            {**_base(), "condition": {"type": "rise_pct", "threshold": 0}},
            "condition.threshold must be > 0",
        ),
        (
            {
                **_base(),
                "condition": {"type": "lt", "threshold": 1, "edge_trigger": "false"},
            },
            "condition.edge_trigger must be a boolean",
        ),
        (
            {
                **_base(),
                "condition": {"type": "changed", "normalize_numbers": "false"},
            },
            "condition.normalize_numbers must be a boolean",
        ),
        (
            {**_base(), "guard": {"emit_on_first_run": "false"}},
            "guard.emit_on_first_run must be a boolean",
        ),
        (
            {**_base_list(), "condition": {"type": "list_diff", "watch_fields": "bad"}},
            "condition.watch_fields",
        ),
        (
            {**_base_list(), "condition": {"type": "list_diff", "filters": "bad"}},
            "condition.filters",
        ),
        (
            {**_base_list(), "condition": {"type": "list_diff", "filters": ["bad"]}},
            "condition.filters",
        ),
        (
            {
                **_base_list(),
                "condition": {
                    "type": "list_diff",
                    "filters": [{"op": "eq", "value": 1}],
                },
            },
            "field",
        ),
        (
            {
                **_base_list(),
                "condition": {
                    "type": "list_diff",
                    "filters": [{"field": "a", "op": "bogus", "value": 1}],
                },
            },
            "Unsupported",
        ),
        (
            {
                **_base_list(),
                "condition": {
                    "type": "list_diff",
                    "filters": [{"field": "a", "op": "eq"}],
                },
            },
            "value",
        ),
        (
            {
                **_base_list(),
                "condition": {
                    "type": "list_diff",
                    "filters": [{"field": "a", "op": "lt", "value": "NaN"}],
                },
            },
            "numeric",
        ),
        ({**_base(), "delivery": "bad"}, "rule_config.delivery must be an object"),
        ({**_base(), "delivery": {"mode": "sms"}}, "Unsupported delivery.mode"),
        ({**_base(), "delivery": {"mode": "agent"}}, "delivery.instruction"),
        ({**_base(), "guard": "bad"}, "rule_config.guard must be an object"),
        ({**_base(), "guard": {"fail_threshold": True}}, "guard.fail_threshold"),
        (
            {**_base_list(), "guard": {"emit_on_first_run": False}},
            "guard.emit_on_first_run is not supported",
        ),
    ]
    for case, expected_detail in invalid_cases:
        with pytest.raises(BusinessError) as exc_info:
            rules.validate_rule_config(case)  # type: ignore[arg-type]
        assert expected_detail in str(exc_info.value.data.get("detail", "")), (
            f"case={case!r} got={exc_info.value.data}"
        )


def test_redact_strips_inapplicable_emit_on_first_run_and_roundtrips():
    legacy = {
        "source": {"url": "https://api.example.com/items"},
        "extract": {"mode": "json_list", "id_field": "id"},
        "condition": {"type": "list_diff"},
        "delivery": {"mode": "bot", "body_template": "old"},
        "guard": {"emit_on_first_run": False, "fail_threshold": 3},
    }
    redacted = rules.redact_rule_config(legacy)
    assert "emit_on_first_run" not in redacted["guard"]
    redacted["delivery"]["body_template"] = "new"
    validated = rules.validate_rule_config(redacted)
    assert validated["delivery"]["body_template"] == "new"
    assert "emit_on_first_run" not in validated["guard"]


def test_extract_json_list_preserves_normalized_id_and_real_regex_timeout():
    items = rules.extract_value(
        [{"_id": 7, "name": "same"}],
        "",
        {"mode": "json_list", "id_field": "_id"},
    )
    assert items == [{"name": "same", "_id": "7"}]
    proj_items = rules.extract_value(
        [{"_id": {"nested": 1}, "name": "obj"}],
        "",
        {
            "mode": "json_list",
            "id_field": "name",
            "fields": {"_id": "_id", "name": "name"},
        },
    )
    assert proj_items == [{"name": "obj", "_id": "obj"}]

    with pytest.raises(ValueError, match="timed out"):
        rules.extract_value(
            None,
            "a" * 40 + "!",
            {"mode": "regex", "pattern": r"^(.*?a){25}b$"},
            regex_timeout_seconds=0.05,
        )

    # Large changed baseline stays evaluable on unchanged polls and truncates diff when changed
    large_cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://api.example.com/blob"},
            "extract": {"mode": "json_path", "path": "text"},
            "condition": {"type": "changed"},
        }
    )
    large_a = "x" * 20_000
    large_b = "y" * 20_000
    base_res = rules.evaluate_rule(large_a, {}, large_cfg, title="Blob")
    assert base_res.is_baseline is True
    unchanged_res = rules.evaluate_rule(
        large_a, base_res.next_state, large_cfg, title="Blob"
    )
    assert unchanged_res.should_emit is False
    assert unchanged_res.diff == {}
    changed_res = rules.evaluate_rule(
        large_b, base_res.next_state, large_cfg, title="Blob"
    )
    assert changed_res.should_emit is True
    assert changed_res.diff["truncated"] is True


@pytest.mark.anyio
async def test_fetch_rule_source_enforces_end_to_end_deadline():
    import asyncio
    from unittest.mock import AsyncMock, patch

    class _SlowResp:
        status_code = 200
        encoding = "utf-8"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def aiter_bytes(self):
            yield b"{"
            await asyncio.sleep(0.5)
            yield b"}"

    class _SlowClient:
        def stream(self, *_a, **_kw):
            return _SlowResp()

    with (
        patch(
            "app.services.bot_trigger_rules.ensure_external_http_url_allowed",
            new=AsyncMock(return_value="https://api.example.com/slow"),
        ),
        pytest.raises(RuntimeError, match="deadline"),
    ):
        await rules.fetch_rule_source(
            {"url": "https://api.example.com/slow", "timeout_seconds": 0.05},
            client=_SlowClient(),
        )


def test_redact_rule_config_masks_sensitive_headers():
    cfg = {
        "source": {
            "url": "https://api.example.com",
            "headers": {
                "Authorization": "Bearer secret",
                "X-API-Key": "k123",
                "X-Custom-Token": "tok",
                "Accept": "application/json",
            },
        }
    }
    redacted = rules.redact_rule_config(cfg)
    assert redacted["source"]["headers"] == {
        "Authorization": "***",
        "X-API-Key": "***",
        "X-Custom-Token": "***",
        "Accept": "application/json",
    }
    assert cfg["source"]["headers"]["Authorization"] == "Bearer secret"


def test_extract_dot_path_and_extract_value():
    nested = {"data": {"items": [{"price": 19.9}, {"price": 29.9}]}}
    assert rules.extract_dot_path(nested, "") == nested
    assert rules.extract_dot_path(nested, "data.items.0.price") == 19.9
    assert rules.extract_dot_path(nested, "data.items.bad") is rules._MISSING
    assert rules.extract_dot_path(nested, "data.items.9") is rules._MISSING
    assert rules.extract_dot_path(nested, "data.missing") is rules._MISSING
    assert rules.extract_dot_path(nested, "data.items.0.price.sub") is rules._MISSING

    assert (
        rules.extract_value(
            nested, "", {"mode": "json_path", "path": "data.items.1.price"}
        )
        == 29.9
    )
    with pytest.raises(ValueError, match="Expected JSON"):
        rules.extract_value(None, "text", {"mode": "json_path", "path": "a"})
    with pytest.raises(ValueError, match="not found"):
        rules.extract_value({}, "", {"mode": "json_path", "path": "a"})

    catalog = {
        "data": [
            "skip-non-dict",
            {"id": "", "name": "empty"},
            {
                "id": "anthropic/claude-x",
                "name": "Claude X",
                "pricing": {"prompt": "0.000003", "completion": "0.000015"},
            },
        ]
    }
    extracted = rules.extract_value(
        catalog,
        "",
        {
            "mode": "json_list",
            "path": "data",
            "id_field": "id",
            "fields": {
                "name": "name",
                "prompt": "pricing.prompt",
                "missing": "no.such",
            },
        },
    )
    assert extracted == [
        {
            "_id": "anthropic/claude-x",
            "name": "Claude X",
            "prompt": "0.000003",
            "missing": None,
        }
    ]
    extracted_all = rules.extract_value(
        {"data": [{"id": "m1", "name": "Model 1"}]},
        "",
        {"mode": "json_list", "path": "data", "id_field": "id"},
    )
    assert extracted_all == [{"_id": "m1", "id": "m1", "name": "Model 1"}]
    with pytest.raises(ValueError, match="Expected JSON"):
        rules.extract_value(
            None, "x", {"mode": "json_list", "path": "data", "id_field": "id"}
        )
    with pytest.raises(ValueError, match="Expected list"):
        rules.extract_value(
            {"data": {}}, "", {"mode": "json_list", "path": "data", "id_field": "id"}
        )

    assert (
        rules.extract_value(
            None,
            "Price: $129.50 today",
            {"mode": "regex", "pattern": r"\$([0-9.]+)", "group": 1},
        )
        == "129.50"
    )
    with pytest.raises(ValueError, match="did not match"):
        rules.extract_value(
            None, "no price", {"mode": "regex", "pattern": r"\$([0-9.]+)", "group": 1}
        )


@pytest.mark.anyio
async def test_fetch_rule_source_security_and_limits():
    source = {
        "type": "http",
        "method": "POST",
        "url": "https://api.example.com/hook",
        "headers": {"X-Test": "ok"},
        "body": {"k": "v"},
        "timeout_seconds": 5,
        "max_response_bytes": 1024,
    }
    client = _FakeHttpClient(_FakeStreamResponse(json.dumps({"price": 42}).encode()))
    with patch.object(
        rules,
        "ensure_external_http_url_allowed",
        new=AsyncMock(return_value="https://api.example.com/hook"),
    ):
        parsed, text = await rules.fetch_rule_source(source, client=client)
    assert parsed == {"price": 42}
    assert '"price": 42' in text
    assert client.calls[0][1]["follow_redirects"] is False
    assert client.calls[0][1]["json"] == {"k": "v"}

    str_source = dict(source, body="raw-body")
    str_client = _FakeHttpClient(_FakeStreamResponse(b"not-json"))
    with patch.object(
        rules,
        "ensure_external_http_url_allowed",
        new=AsyncMock(return_value="https://api.example.com/hook"),
    ):
        parsed, text = await rules.fetch_rule_source(str_source, client=str_client)
    assert parsed is None
    assert text == "not-json"
    assert str_client.calls[0][1]["content"] == "raw-body"

    err_client = _FakeHttpClient(_FakeStreamResponse(b"nope", status_code=503))
    with (
        patch.object(
            rules,
            "ensure_external_http_url_allowed",
            new=AsyncMock(return_value="https://api.example.com/hook"),
        ),
        pytest.raises(RuntimeError, match="HTTP 503"),
    ):
        await rules.fetch_rule_source(source, client=err_client)

    big_client = _FakeHttpClient(_FakeStreamResponse(b"x" * 2048, chunk_size=512))
    with (
        patch.object(
            rules,
            "ensure_external_http_url_allowed",
            new=AsyncMock(return_value="https://api.example.com/hook"),
        ),
        pytest.raises(RuntimeError, match="max_response_bytes"),
    ):
        await rules.fetch_rule_source(source, client=big_client)

    # Exercise default httpx2 client creation path cleanly.
    fake_async_client = _FakeHttpClient(_FakeStreamResponse(b'{"ok":true}'))
    fake_client_kwargs: dict = {}

    @asynccontextmanager
    async def _fake_client_cm(*args, **kwargs):
        fake_client_kwargs.update(kwargs)
        yield fake_async_client

    fake_httpx2 = SimpleNamespace(
        AsyncClient=lambda *args, **kwargs: _fake_client_cm(*args, **kwargs)
    )
    with (
        patch.dict("sys.modules", {"httpx2": fake_httpx2}),
        patch.object(
            rules,
            "ensure_external_http_url_allowed",
            new=AsyncMock(return_value="https://api.example.com/hook"),
        ),
    ):
        parsed, _ = await rules.fetch_rule_source(dict(source, body=None))
    assert parsed == {"ok": True}
    assert fake_client_kwargs["trust_env"] is False

    from app.core.network_security import _ValidatedExternalUrl

    pinned_client = _FakeHttpClient(_FakeStreamResponse(b'{"ok":true}'))
    validated = _ValidatedExternalUrl(
        "https://api.example.com/hook",
        host="api.example.com",
        resolved_ips=("93.184.216.34",),
    )
    with patch.object(
        rules,
        "ensure_external_http_url_allowed",
        new=AsyncMock(return_value=validated),
    ):
        pinned_parsed, _ = await rules.fetch_rule_source(
            dict(source, body=None), client=pinned_client
        )
    assert pinned_parsed == {"ok": True}
    pinned_method, pinned_url = pinned_client.calls[0][0]
    assert pinned_method == "POST"
    assert "93.184.216.34" in pinned_url
    assert pinned_client.calls[0][1]["headers"]["Host"] == "api.example.com"
    assert pinned_client.calls[0][1]["extensions"] == {
        "sni_hostname": "api.example.com"
    }


def test_evaluate_changed_threshold_and_pct_conditions():
    changed_cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_path", "path": "price"},
            "condition": {"type": "changed"},
            "delivery": {
                "title_template": "{title} ({old}->{new})",
                "body_template": "New={new}",
            },
        }
    )
    r1 = rules.evaluate_rule("100.0", {}, changed_cfg, title="Item")
    assert r1.should_emit is False
    assert r1.is_baseline is True

    # Decimal equivalence prevents false positives ("100.0" == "100.00")
    r2 = rules.evaluate_rule("100.00", r1.next_state, changed_cfg, title="Item")
    assert r2.should_emit is False

    r3 = rules.evaluate_rule("95.5", r2.next_state, changed_cfg, title="Item")
    assert r3.should_emit is True
    assert r3.summary_title == "Item (100.00->95.5)"
    assert r3.summary_body == "New=95.5"
    # Direct _render_template leaves unmatched placeholders intact
    assert (
        rules._render_template("New={new} {unknown}", {"new": "95.5"})
        == "New=95.5 {unknown}"
    )

    # Non-numeric & bool/inf helpers + threshold edge triggering
    for op, v_base, v_hit, v_stay in [
        ("lt", "110", "90", "85"),
        ("lte", "110", "100", "95"),
        ("gt", "90", "110", "120"),
        ("gte", "90", "100", "105"),
    ]:
        t_cfg = rules.validate_rule_config(
            {
                "source": {"url": "https://a.com"},
                "extract": {"mode": "json_path", "path": "price"},
                "condition": {"type": op, "threshold": 100, "edge_trigger": True},
            }
        )
        t0 = rules.evaluate_rule(v_base, {}, t_cfg, title="Price")
        assert t0.should_emit is False
        t1 = rules.evaluate_rule(v_hit, t0.next_state, t_cfg, title="Price")
        assert t1.should_emit is True
        # Edge trigger suppresses repeated alerts while still inside threshold
        t2 = rules.evaluate_rule(v_stay, t1.next_state, t_cfg, title="Price")
        assert t2.should_emit is False

    with pytest.raises(ValueError, match="Expected numeric"):
        rules.evaluate_rule(True, {}, t_cfg, title="Price")

    # drop_pct and rise_pct
    drop_cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_path", "path": "price"},
            "condition": {"type": "drop_pct", "threshold": 10},
        }
    )
    d0 = rules.evaluate_rule(100, {}, drop_cfg, title="Shoe")
    assert d0.is_baseline is True
    assert (
        rules.evaluate_rule(95, d0.next_state, drop_cfg, title="Shoe").should_emit
        is False
    )
    d2 = rules.evaluate_rule(80, d0.next_state, drop_cfg, title="Shoe")
    assert d2.should_emit is True
    assert d2.diff["pct_change"] == "-20.00"
    assert (
        rules.evaluate_rule(
            10, {"initialized": True, "value": 0}, drop_cfg, title="Shoe"
        ).should_emit
        is False
    )

    rise_cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_path", "path": "price"},
            "condition": {"type": "rise_pct", "threshold": 20},
        }
    )
    assert (
        rules.evaluate_rule(
            125, {"initialized": True, "value": 100}, rise_cfg, title="Token"
        ).should_emit
        is True
    )


def test_evaluate_list_diff_openrouter_style_with_filters_and_antiflicker():
    cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://openrouter.ai/api/v1/models"},
            "extract": {
                "mode": "json_list",
                "path": "data",
                "id_field": "id",
                "fields": {"name": "name", "prompt": "pricing.prompt"},
            },
            "condition": {
                "type": "list_diff",
                "watch_fields": ["prompt"],
                "filters": [
                    {"field": "_id", "op": "contains", "value": "acme"},
                    {"field": "prompt", "op": "gte", "value": 0},
                ],
            },
            "guard": {"missing_confirmations": 2},
        }
    )
    snap1 = [
        {"_id": "acme/a", "name": "A", "prompt": "0.00001"},
        {"_id": "acme/b", "name": "B", "prompt": "0.00002"},
        {"_id": "other/z", "name": "Z", "prompt": "0.00009"},
    ]
    r0 = rules.evaluate_rule(snap1, {}, cfg, title="Models")
    assert r0.should_emit is False
    assert r0.is_baseline is True
    assert set(r0.next_state["items"].keys()) == {"acme/a", "acme/b"}
    assert set(r0.next_state["items"]["acme/a"].keys()) == {"prompt"}

    # Trailing zero difference should NOT emit; transient missing acme/b waits for 2nd miss.
    snap2 = [
        {"_id": "acme/a", "name": "A", "prompt": "0.000010"},
    ]
    r1 = rules.evaluate_rule(snap2, r0.next_state, cfg, title="Models")
    assert r1.should_emit is False
    assert r1.next_state["missing_counts"] == {"acme/b": 1}

    # Now acme/b is confirmed removed, acme/a price changed, acme/c added.
    snap3 = [
        {"_id": "acme/a", "name": "A", "prompt": "0.000005"},
        {"_id": "acme/c", "name": "C", "prompt": "0"},
    ]
    r2 = rules.evaluate_rule(snap3, r1.next_state, cfg, title="Models")
    assert r2.should_emit is True
    assert r2.diff["added"] == ["acme/c"]
    assert r2.diff["removed"] == ["acme/b"]
    assert r2.diff["changed"] == [
        {"id": "acme/a", "changes": {"prompt": {"old": "0.000010", "new": "0.000005"}}}
    ]
    assert "Added (1)" in r2.summary_body
    assert "Removed (1)" in r2.summary_body
    assert "Changed (1)" in r2.summary_body

    # Verify filter ops: is_zero, eq, ne, lt, lte, gt, missing field, non-numeric
    assert (
        rules._item_matches_filters({"p": "0"}, [{"field": "p", "op": "is_zero"}])
        is True
    )
    assert (
        rules._item_matches_filters({"p": "1"}, [{"field": "p", "op": "is_zero"}])
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "1"}, [{"field": "p", "op": "eq", "value": 1}]
        )
        is True
    )
    assert (
        rules._item_matches_filters(
            {"p": "2"}, [{"field": "p", "op": "eq", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "1"}, [{"field": "p", "op": "ne", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "2"}, [{"field": "p", "op": "ne", "value": 1}]
        )
        is True
    )
    assert (
        rules._item_matches_filters(
            {"p": "2"}, [{"field": "p", "op": "lt", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "2"}, [{"field": "p", "op": "lte", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "0"}, [{"field": "p", "op": "gt", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "0"}, [{"field": "p", "op": "gte", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters(
            {"p": "abc"}, [{"field": "p", "op": "lt", "value": 1}]
        )
        is False
    )
    assert (
        rules._item_matches_filters({}, [{"field": "p", "op": "eq", "value": 1}])
        is False
    )
    assert (
        rules._item_matches_filters(
            {"s": "foo"}, [{"field": "s", "op": "contains", "value": "bar"}]
        )
        is False
    )


def test_evaluate_dedup_new_daily_hot_topics():
    cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://news.example.com/hot"},
            "extract": {"mode": "json_list", "path": "items", "id_field": "id"},
            "condition": {"type": "dedup_new", "max_items": 2},
            "guard": {"max_seen_ids": 10},
        }
    )
    items1 = [
        {"_id": "1", "title": "Topic 1", "url": "https://x/1"},
        {"_id": "2", "title": "Topic 2"},
        {"_id": "3", "title": "Topic 3"},
    ]
    r0 = rules.evaluate_rule(items1, {}, cfg, title="Daily Hot")
    assert r0.should_emit is True
    assert r0.diff["count"] == 2
    assert r0.diff["total_new"] == 3
    assert "1. Topic 1 (https://x/1)" in r0.summary_body
    assert "2. Topic 2" in r0.summary_body

    # Re-running with same items produces zero notifications
    r1 = rules.evaluate_rule(items1, r0.next_state, cfg, title="Daily Hot")
    assert r1.should_emit is False

    # Adding a brand-new item emits only that item
    r2 = rules.evaluate_rule(
        items1 + [{"_id": "4", "title": "Topic 4"}],
        r1.next_state,
        cfg,
        title="Daily Hot",
    )
    assert r2.should_emit is True
    assert [it["_id"] for it in r2.diff["items"]] == ["4"]

    # Bounded seen_ids: never evict IDs still present in the current feed.
    no_first = rules.validate_rule_config(
        {
            "source": {"url": "https://news.example.com/hot"},
            "extract": {"mode": "json_list", "path": "items", "id_field": "id"},
            "condition": {"type": "dedup_new"},
            "guard": {"emit_on_first_run": False, "max_seen_ids": 10},
        }
    )
    with pytest.raises(ValueError, match="exceeding guard.max_seen_ids"):
        rules.evaluate_rule(
            [{"_id": str(i), "title": f"T{i}"} for i in range(15)],
            {},
            no_first,
            title="Hot",
        )
    cap_items = [{"_id": str(i), "title": f"T{i}"} for i in range(10)]
    rb = rules.evaluate_rule(cap_items, {}, no_first, title="Hot")
    assert rb.should_emit is False
    assert rb.is_baseline is True
    assert len(rb.next_state["seen_ids"]) == 10
    rb_same = rules.evaluate_rule(cap_items, rb.next_state, no_first, title="Hot")
    assert rb_same.should_emit is False
    assert rb_same.next_state["seen_ids"] == rb.next_state["seen_ids"]


def test_decimal_and_format_helpers():
    assert rules._to_decimal(None) is None
    assert rules._to_decimal(True) is None
    assert rules._to_decimal(float("nan")) is None
    assert rules._to_decimal("  ") is None
    assert rules._to_decimal("not-num") is None
    assert rules._to_decimal("1,299.50") == rules.Decimal("1299.50")
    assert rules._to_decimal("1,25") is None
    assert rules._to_decimal("1,2,3") is None
    assert rules._values_equal(1, True) is False
    assert rules._values_equal(0, False) is False
    assert rules._values_equal(1, 1.0) is True
    assert rules._to_decimal(rules.Decimal("3.14")) == rules.Decimal("3.14")
    assert rules._to_decimal(rules.Decimal("Infinity")) is None
    assert rules._to_decimal(["x"]) is None
    assert rules._format_scalar(None) == ""
    assert rules._format_scalar({"a": 1}) == '{"a": 1}'


def test_evaluate_rule_bounds_state_diff_and_charset():
    cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_path", "path": "value"},
            "condition": {"type": "changed"},
            "guard": {"emit_on_first_run": True},
        }
    )
    with pytest.raises(ValueError, match="NUL character"):
        rules.evaluate_rule("bad\x00value", {}, cfg, title="Bad")
    with pytest.raises(ValueError, match="exceeds limit"):
        rules.evaluate_rule("x" * 70_000, {}, cfg, title="Huge")


def test_extract_rss_and_atom_feeds_and_validation():
    rss_cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://news.example.com/rss"},
            "extract": {"mode": "rss"},
            "condition": {"type": "dedup_new"},
        }
    )
    assert rss_cfg["extract"] == {"mode": "rss"}

    with pytest.raises(BusinessError):
        rules.validate_rule_config(
            {
                "source": {"url": "https://news.example.com/rss"},
                "extract": {"mode": "rss"},
                "condition": {"type": "changed"},
            }
        )

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Feed</title>
      <item>
        <title>First Post</title>
        <link>https://example.com/1</link>
        <guid>post-1</guid>
        <pubDate>Thu, 31 Dec 2026 10:00:00 GMT</pubDate>
        <description>Hello world</description>
      </item>
      <item>
        <title>No ID Post</title>
        <link>https://example.com/2</link>
      </item>
    </channel></rss>"""
    rss_items = rules.extract_value(None, rss_xml, {"mode": "rss"})
    assert len(rss_items) == 2
    assert rss_items[0]["_id"] == "post-1"
    assert rss_items[0]["title"] == "First Post"
    assert rss_items[0]["url"] == "https://example.com/1"
    assert rss_items[1]["_id"] == "https://example.com/2"

    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Releases</title>
      <entry>
        <id>tag:example.com,2026:v1.2.0</id>
        <title>Release v1.2.0</title>
        <link href="https://example.com/releases/v1.2.0" />
        <updated>2026-12-31T12:00:00Z</updated>
        <summary>New features</summary>
      </entry>
    </feed>"""
    atom_items = rules.extract_value(None, atom_xml, {"mode": "rss"})
    assert atom_items == [
        {
            "_id": "tag:example.com,2026:v1.2.0",
            "title": "Release v1.2.0",
            "url": "https://example.com/releases/v1.2.0",
            "published": "2026-12-31T12:00:00Z",
            "summary": "New features",
        }
    ]

    r1 = rules.evaluate_rule(rss_items, {}, rss_cfg, title="News RSS")
    assert r1.should_emit is True
    assert r1.diff["count"] == 2
    assert (
        rules.evaluate_rule(
            rss_items, r1.next_state, rss_cfg, title="News RSS"
        ).should_emit
        is False
    )

    for bad_xml in [
        "",
        "<!DOCTYPE foo [<!ENTITY xxe 'bar'>]><rss/>",
        "<not-closed>",
        "<html><body>not a feed</body></html>",
    ]:
        with pytest.raises(ValueError):
            rules.extract_value(None, bad_xml, {"mode": "rss"})


def test_validate_rule_config_rejects_unknown_keys():
    with pytest.raises(BusinessError, match="validation_error") as exc_info:
        rules.validate_rule_config(
            {
                "source": {"url": "https://a.com"},
                "extract": {"mode": "json_path", "path": "x"},
                "condition": {"type": "changed"},
                "delivery": {"mode": "template", "template": "bad key"},
            }
        )
    assert "template" in exc_info.value.data["detail"]


def test_validate_rule_config_rejects_unknown_template_placeholders():
    with pytest.raises(BusinessError) as exc_info:
        rules.validate_rule_config(
            {
                "source": {"url": "https://a.com"},
                "extract": {"mode": "json_list", "path": "data", "id_field": "id"},
                "condition": {"type": "list_diff"},
                "delivery": {"mode": "template", "body_template": "{checked_at}"},
            }
        )
    assert "checked_at" in exc_info.value.data["detail"]

    ok_cfg = rules.validate_rule_config(
        {
            "source": {"url": "https://a.com"},
            "extract": {"mode": "json_list", "path": "data", "id_field": "id"},
            "condition": {"type": "list_diff"},
            "delivery": {
                "mode": "template",
                "body_template": "新增 {added_list}；下线 {removed_list}；改价 {changed_list}",
            },
        }
    )
    r0 = rules.evaluate_rule([{"_id": "a", "p": "1"}], {}, ok_cfg, title="M")
    r1 = rules.evaluate_rule([{"_id": "b", "p": "2"}], r0.next_state, ok_cfg, title="M")
    assert r1.summary_body == "新增 b；下线 a；改价 无"
