"""Authorized on-demand tool discovery for Agent runs.

A large MCP/custom catalog makes every model turn pay for every tool schema.
This module keeps a compact *always visible* set and exposes two read-only
metadata tools instead:

``discover_tools``
    Search the catalog that the current Agent is already authorized to use.
``load_tools``
    Add exact tool names to the schema list sent on the next model turn.

Security invariants:

- The catalog is derived only from the tool definitions the existing loaders
  produced for this Agent. Discovery never loads a Tool row of its own, never
  widens the configured set, and never changes the execution boundary: a
  discovered call still goes through the same authorization and approval path
  as an always-visible call.
- Custom tools are re-checked with the canonical ``authorize_tool_context``
  before their metadata enters the catalog, so a schema whose execution would
  be denied is not exposed either.
- Names restored from a resumed run are re-validated against the freshly
  authorized catalog; anything that disappeared (config change, revoked share,
  disabled tool) is dropped instead of being re-exposed.

The state object is deliberately transport-agnostic: the durable Agent run
binds it to the loop's per-turn tool list, while ``AgentService`` (workflow
Agent nodes) can use the same object directly.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.llm.tools import tool_registry
from app.llm.tools.memory_tools import get_memory_tools

logger = logging.getLogger(__name__)

DISCOVER_TOOLS_TOOL = "discover_tools"
LOAD_TOOLS_TOOL = "load_tools"
UNLOAD_TOOLS_TOOL = "unload_tools"
DISCOVERY_TOOL_NAMES: frozenset[str] = frozenset(
    {DISCOVER_TOOLS_TOOL, LOAD_TOOLS_TOOL, UNLOAD_TOOLS_TOOL}
)

#: Fallback labels for event consumers; chat localizes these by internal name.
DISCOVERY_TOOL_DISPLAY_NAMES: dict[str, str] = {
    DISCOVER_TOOLS_TOOL: "Discover Tools",
    LOAD_TOOLS_TOOL: "Load Tools",
    UNLOAD_TOOLS_TOOL: "Unload Tools",
}

#: Core Agent capabilities, including tools injected outside the registry.
CORE_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "ask_user",
        "list_knowledge_bases",
        "knowledge_search",
        "search_knowledge_base",
        "platform_get_guide",
        "read_tool_result",
        "list_assets",
        "inspect_asset",
        "read_asset",
        "search_asset",
        "materialize_asset",
        "view_asset",
        "read",
        "edit",
        "write",
        "bash",
    }
)

#: For catalogs with discoverable tools, tier when either threshold is exceeded.
DEFAULT_MIN_DISCOVERABLE_TOOLS = 20
DEFAULT_SCHEMA_TOKEN_BUDGET = 4096
DEFAULT_SEARCH_LIMIT = 8
MAX_SEARCH_LIMIT = 20
MAX_LOADED_TOOLS = 24
_DESCRIPTION_LIMIT = 180
_MAX_QUERY_LENGTH = 512
_MAX_PRIMARY_TERMS = 24

#: Latin words/digits and CJK runs. Chinese queries are common, so tokenizing
#: must not drop CJK text; CJK runs are also expanded into bigrams for partial
#: substring matches (e.g. 「日历」 inside 「创建日历事件」).
_TERM_RE = re.compile(r"[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_MAX_QUERY_TERMS = 24


def _schema_dict(tool: Any) -> dict[str, Any]:
    """Return an OpenAI tool schema for a dict or a ``ToolDefinition``."""
    if isinstance(tool, Mapping):
        return dict(tool)
    dump = getattr(tool, "model_dump", None)
    if callable(dump):
        value = dump()
        if isinstance(value, Mapping):
            return dict(value)
    return {}


def _function_dict(tool: Any) -> dict[str, Any]:
    function = _schema_dict(tool).get("function")
    return dict(function) if isinstance(function, Mapping) else {}


def _function_name(tool: Any) -> str:
    name = _function_dict(tool).get("name")
    return name if isinstance(name, str) else ""


def estimate_tool_schema_tokens(tools: Sequence[Any] | None) -> int:
    """Conservative size estimate used only for the activation decision."""
    if not tools:
        return 0
    payload = json.dumps(
        [_schema_dict(tool) for tool in tools],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return (len(payload) + 3) // 4


def _short_description(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= _DESCRIPTION_LIMIT:
        return text
    return text[: _DESCRIPTION_LIMIT - 1].rstrip() + "…"


def _parameter_metadata(
    parameters: Any,
) -> tuple[list[str], list[str], dict[str, str]]:
    """Extract ordered parameter names, required names, and compact type map."""
    if not isinstance(parameters, Mapping):
        return [], [], {}
    properties = parameters.get("properties")
    if not isinstance(properties, Mapping):
        return [], [], {}
    raw_required = parameters.get("required")
    required_names = (
        [str(item) for item in raw_required if str(item) in properties]
        if isinstance(raw_required, (list, tuple))
        else []
    )
    ordered = list(required_names)
    ordered.extend(str(name) for name in properties if str(name) not in ordered)
    param_types: dict[str, str] = {}
    for name in ordered:
        prop = properties.get(name)
        if not isinstance(prop, Mapping):
            continue
        raw_type = prop.get("type")
        if isinstance(raw_type, list):
            param_types[name] = "|".join(str(item) for item in raw_type)
        elif raw_type:
            param_types[name] = str(raw_type)
    return ordered, required_names, param_types


def _parameter_names(parameters: Any) -> list[str]:
    ordered, _, _ = _parameter_metadata(parameters)
    return ordered


def _build_search_description(
    name: str,
    raw_description: str,
    localized_labels: Mapping[str, str] | None = None,
) -> str:
    """Combine normalized description with optional bilingual display labels."""
    parts = [raw_description] if raw_description else []
    if localized_labels:
        label = localized_labels.get(name)
        if label:
            parts.append(label)
    return " ".join(parts)


def _platform_bilingual_labels() -> dict[str, str]:
    from app.services.colsland_bot_platform_tools import (
        get_colsland_bot_platform_display_names,
    )

    en_names = get_colsland_bot_platform_display_names("en")
    zh_names = get_colsland_bot_platform_display_names("zh")
    labels: dict[str, str] = {}
    for name in set(en_names) | set(zh_names):
        parts = [p for p in (en_names.get(name), zh_names.get(name)) if p]
        if parts:
            labels[name] = " ".join(dict.fromkeys(parts))
    return labels


def _source_label(name: str) -> str:
    from app.services.colsland_bot_platform_tools import (
        get_colsland_bot_platform_tool_group,
    )

    platform_group = get_colsland_bot_platform_tool_group(name)
    if platform_group is not None:
        return platform_group
    if name.startswith("mcp_server_"):
        return "MCP Server"
    if name.startswith("mcp_"):
        return "MCP"
    if name.startswith("custom_"):
        return "Custom"
    if name.startswith("skill_"):
        return "Skill"
    return "Builtin"


def _search_terms(query: str) -> tuple[list[str], list[str]]:
    """Split a bounded query into match terms and the primary terms.

    Latin words and CJK runs are primary terms; CJK runs longer than two
    characters also contribute bigrams so a natural-language Chinese query
    (「创建日历事件」) matches a shorter tool description (「日历 事件」).
    """
    bounded_query = query[:_MAX_QUERY_LENGTH].lower()
    primary = [
        match.group()
        for _, match in zip(range(_MAX_PRIMARY_TERMS), _TERM_RE.finditer(bounded_query))
    ]
    # Keep every primary term before adding optional CJK bigrams, so early long
    # CJK runs cannot crowd later query words out of the bounded match set.
    expanded = list(dict.fromkeys(primary))[:_MAX_QUERY_TERMS]
    seen = set(expanded)
    remaining = _MAX_QUERY_TERMS - len(expanded)
    for run in primary:
        if remaining <= 0:
            break
        if run[0].isascii() or len(run) <= 2:
            continue
        unseen: list[str] = []
        run_seen: set[str] = set()
        for index in range(len(run) - 1):
            term = run[index : index + 2]
            if term not in seen and term not in run_seen:
                unseen.append(term)
                run_seen.add(term)
        # If the run is longer than the remaining budget, retain its suffix
        # bigram as well as the leading ones instead of silently losing it.
        if len(unseen) > remaining:
            unseen = [*unseen[: remaining - 1], unseen[-1]]
        for term in unseen:
            expanded.append(term)
            seen.add(term)
            remaining -= 1
    return expanded, primary


def _name_words(name: str) -> list[str]:
    spaced = _CAMEL_SPLIT_RE.sub(" ", name)
    return _TERM_RE.findall(spaced.lower())


@dataclass(slots=True)
class ToolCatalogEntry:
    """One authorized tool that can be discovered and then loaded."""

    name: str
    description: str
    search_description: str
    group: str
    required_parameters: list[str]
    raw: Any
    order: int
    mandatory_parameters: list[str] = field(default_factory=list)
    parameter_types: dict[str, str] = field(default_factory=dict)

    def compact(self, *, loaded: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "group": self.group,
            "description": self.description,
            "parameters": self.required_parameters,
            "loaded": loaded,
        }
        if self.mandatory_parameters:
            payload["required"] = self.mandatory_parameters
        if self.parameter_types:
            payload["param_types"] = self.parameter_types
        return payload


DEFAULT_LAZY_AUTO_LOAD_LIMIT = 8


@dataclass(slots=True)
class ToolDiscoveryState:
    """Active discovery mode for one Agent round.

    ``tools_for_turn`` is the only thing the model loop needs; the discovery
    tools themselves are executed by :meth:`execute` through the caller's
    existing ``execute_tool_call`` wrapper.
    """

    catalog: dict[str, ToolCatalogEntry]
    core_names: tuple[str, ...]
    meta_tools: list[Any]
    loaded: list[str] = field(default_factory=list)
    max_loaded: int = MAX_LOADED_TOOLS
    #: Awaited after a load changes the visible set so the run can persist it.
    on_loaded_change: Callable[[list[str]], Awaitable[None]] | None = None
    #: Names declared to the model in the current iteration.
    turn_visible_names: set[str] | None = None
    #: Lazy placeholder -> coroutine returning expanded tool schemas.
    lazy_loaders: dict[str, Callable[[], Awaitable[list[Any]]]] = field(
        default_factory=dict
    )
    #: Expanded tool name prefix -> lazy placeholder name (used on run resume).
    lazy_prefix_loaders: dict[str, str] = field(default_factory=dict)
    #: Optional schema transformer applied to lazily expanded entries.
    entry_factory: Callable[[dict[str, Any]], Any] | None = None
    #: Max tools auto-loaded when expanding a lazy placeholder (larger sets stay searchable).
    lazy_auto_load_limit: int = DEFAULT_LAZY_AUTO_LOAD_LIMIT

    @property
    def loaded_names(self) -> list[str]:
        return list(self.loaded)

    def handles(self, tool_name: str) -> bool:
        return tool_name in DISCOVERY_TOOL_NAMES

    def is_visible(self, tool_name: str) -> bool:
        """Whether this tool was declared to the model in the current turn."""
        if tool_name in DISCOVERY_TOOL_NAMES or tool_name in self.core_names:
            return True
        if self.turn_visible_names is not None:
            return tool_name in self.turn_visible_names
        return tool_name in self.loaded

    def touch(self, tool_name: str) -> None:
        """Refresh a loaded tool's recency after it was actually called.

        Recency lives in ``loaded`` order and is persisted with the next
        selection change or pause snapshot, so a tool call never costs a
        database write while eviction still reflects real usage.
        """
        if tool_name in self.loaded:
            self.loaded.remove(tool_name)
            self.loaded.append(tool_name)

    async def reduce_for_retry(self) -> list[str]:
        """Shed optional tool schemas for a context-overflow retry.

        Only tools the model loaded on demand are removed; always-visible and
        discovery tools remain declared. Returns the exact removed names so a
        retry can report what changed. An empty list means no further schema
        reduction is available here — callers must not claim a reduction or
        retry on that basis.
        """
        removed = list(self.loaded)
        if not removed:
            return []
        self.loaded.clear()
        if self.on_loaded_change is not None:
            try:
                await self.on_loaded_change([])
            except Exception:
                # In-memory reduction still applies to the current attempt; a
                # resumed run revalidates the persisted selection.
                logger.warning(
                    "Failed to persist discovered tool selection",
                    exc_info=True,
                )
        return removed

    def undiscovered_error(self, tool_name: str) -> str:
        return json.dumps(
            {
                "error": (
                    f"Tool '{tool_name}' is not loaded. Call discover_tools "
                    "with capability keywords, then load_tools with the exact "
                    "name before calling it."
                ),
                "tool_name": tool_name,
                "success": False,
            },
            ensure_ascii=False,
        )

    def tools_for_turn(self) -> list[Any]:
        """Return and snapshot the exact schema list for this model call."""
        visible: list[Any] = list(self.meta_tools)
        visible_names = set(DISCOVERY_TOOL_NAMES)
        for name in self.core_names:
            entry = self.catalog.get(name)
            if entry is not None:
                visible.append(entry.raw)
                visible_names.add(name)
        for name in self.loaded:
            if name in self.core_names:
                continue
            entry = self.catalog.get(name)
            if entry is not None:
                visible.append(entry.raw)
                visible_names.add(name)
        self.turn_visible_names = visible_names
        return visible

    # ------------------------------------------------------------------
    # discovery metadata tools
    # ------------------------------------------------------------------
    async def execute(self, tool_name: str, arguments: Any) -> str:
        """Execute a discovery tool. Returns a JSON tool-result string."""
        args = arguments if isinstance(arguments, Mapping) else {}
        if tool_name == DISCOVER_TOOLS_TOOL:
            return self._search(args)
        if tool_name == LOAD_TOOLS_TOOL:
            return await self._load(args)
        if tool_name == UNLOAD_TOOLS_TOOL:
            return await self._unload(args)
        return json.dumps(
            {"error": f"unsupported discovery tool: {tool_name}"},
            ensure_ascii=False,
        )

    def _search(self, args: Mapping[str, Any]) -> str:
        query = str(args.get("query") or "")[:_MAX_QUERY_LENGTH].strip()
        loaded_only = bool(args.get("loaded_only", False))
        limit = _clamp_int(args.get("limit"), DEFAULT_SEARCH_LIMIT, 1, MAX_SEARCH_LIMIT)
        terms, primary_terms = _search_terms(query)
        loaded = set(self.loaded)
        ranked: list[tuple[int, ToolCatalogEntry]] = []
        for entry in self.catalog.values():
            if entry.name in self.core_names:
                continue
            if loaded_only and entry.name not in loaded:
                continue
            score = _score_entry(entry, query, terms, primary_terms)
            # A non-empty query that matches nothing returns no candidates;
            # an empty query lists the whole catalog.
            if query and score <= 0:
                continue
            ranked.append((score, entry))
        ranked.sort(key=lambda item: (-item[0], item[1].order))
        total = len(ranked)
        # The offset is bounded by the result set, not a fixed number, so
        # catalogs larger than any arbitrary constant stay traversable.
        offset = _clamp_int(args.get("offset"), 0, 0, total)
        page = ranked[offset : offset + limit]
        consumed = offset + len(page)
        return json.dumps(
            {
                "tools": [
                    entry.compact(loaded=entry.name in loaded) for _, entry in page
                ],
                "currently_loaded": list(self.loaded),
                "total_matches": total,
                "offset": offset,
                "limit": limit,
                "next_offset": consumed if consumed < total else None,
                "discoverable_tools": len(self.catalog) - len(self.core_names),
                "note": (
                    "Call load_tools with exact names from this result before "
                    "calling them. Omit the query to page through the full "
                    "catalog; pass loaded_only=true to inspect currently loaded tools."
                ),
            },
            ensure_ascii=False,
        )

    def _normalize_names(self, args: Mapping[str, Any]) -> list[str]:
        raw_names = args.get("names")
        if isinstance(raw_names, str):
            candidates = [raw_names]
        elif isinstance(raw_names, Sequence) and not isinstance(
            raw_names, (bytes, bytearray)
        ):
            candidates = [str(item) for item in raw_names]
        else:
            candidates = []

        normalized: list[str] = []
        seen: set[str] = set()
        for item in candidates:
            name = item.strip()
            if name and name not in seen:
                seen.add(name)
                normalized.append(name)
        return normalized

    async def _expand_lazy(self, placeholder_name: str) -> tuple[list[str], str | None]:
        loader = self.lazy_loaders.get(placeholder_name)
        if loader is None:
            return [], None
        try:
            raw_tools = await loader()
        except Exception as exc:
            logger.warning(
                "Lazy tool expansion failed for %s: %s",
                placeholder_name,
                exc,
            )
            from app.services.error_messages import exception_to_user_message

            return [], exception_to_user_message(
                exc, fallback_key="tool_execution_failed"
            )

        factory = self.entry_factory or (lambda schema: schema)
        added_names: list[str] = []
        next_order = max((entry.order for entry in self.catalog.values()), default=-1) + 1
        for raw_tool in raw_tools:
            schema = _schema_dict(raw_tool)
            name = _function_name(schema)
            if not name or name in DISCOVERY_TOOL_NAMES or name in self.core_names:
                continue
            function = _function_dict(schema)
            search_description = " ".join(
                str(function.get("description") or "").split()
            )
            ordered_params, mandatory_params, param_types = _parameter_metadata(
                function.get("parameters")
            )
            self.catalog[name] = ToolCatalogEntry(
                name=name,
                description=_short_description(search_description),
                search_description=search_description,
                group=_source_label(name),
                required_parameters=ordered_params,
                mandatory_parameters=mandatory_params,
                parameter_types=param_types,
                raw=factory(schema),
                order=next_order,
            )
            next_order += 1
            added_names.append(name)
        return added_names, None

    async def _load(self, args: Mapping[str, Any]) -> str:
        added: list[str] = []
        already: list[str] = []
        unknown: list[str] = []
        evicted: list[str] = []
        deferred: list[str] = []
        failed: dict[str, str] = {}
        expanded_servers: dict[str, list[dict[str, Any]]] = {}

        requested: list[str] = []
        queued_set: set[str] = set()
        for name in self._normalize_names(args):
            if name in self.core_names or name in DISCOVERY_TOOL_NAMES:
                already.append(name)
                continue
            if name in self.lazy_loaders:
                expanded_names, error = await self._expand_lazy(name)
                if error:
                    failed[name] = error
                    continue
                if len(expanded_names) <= self.lazy_auto_load_limit:
                    for exp_name in expanded_names:
                        if exp_name in self.loaded:
                            already.append(exp_name)
                            self.touch(exp_name)
                        elif exp_name not in queued_set:
                            queued_set.add(exp_name)
                            requested.append(exp_name)
                else:
                    expanded_servers[name] = [
                        self.catalog[exp_name].compact(
                            loaded=exp_name in self.loaded
                        )
                        for exp_name in expanded_names
                        if exp_name in self.catalog
                    ]
                continue
            if name in self.loaded:
                already.append(name)
                self.touch(name)
                continue
            if name not in self.catalog:
                unknown.append(name)
                continue
            if name not in queued_set:
                queued_set.add(name)
                requested.append(name)

        # A tool declared already visible in this request must remain loaded;
        # otherwise the response would claim it is visible while evicting it.
        protected = set(already).intersection(self.loaded)
        available = max(0, self.max_loaded - len(protected))
        if len(requested) > available:
            deferred = requested[available:]
            requested = requested[:available]
        overflow = max(0, len(self.loaded) + len(requested) - self.max_loaded)
        if overflow:
            evictable = [name for name in self.loaded if name not in protected]
            evicted = evictable[:overflow]
            evicted_names = set(evicted)
            self.loaded = [name for name in self.loaded if name not in evicted_names]
        self.loaded.extend(requested)
        added = requested

        if added and self.on_loaded_change is not None:
            try:
                await self.on_loaded_change(self.loaded_names)
            except Exception:
                # Persistence is best effort: the loaded schemas are still
                # valid for this run, and a rebuild revalidates them.
                logger.warning(
                    "Failed to persist discovered tool selection",
                    exc_info=True,
                )

        result: dict[str, Any] = {
            "loaded": added,
            "already_visible": already,
            "currently_loaded": list(self.loaded),
        }
        if unknown:
            result["unknown"] = unknown
        if failed:
            result["failed"] = failed
        if expanded_servers:
            result["expanded_servers"] = expanded_servers
        if evicted:
            result["evicted"] = evicted
        if deferred:
            result["not_loaded_limit_reached"] = deferred
        if added:
            result["note"] = (
                "Loaded tools are callable on the next turn. Oldest loaded tools "
                "are evicted automatically when the limit is reached; call "
                "unload_tools to free space deliberately."
            )
        elif expanded_servers:
            result["note"] = (
                "Server expanded with too many tools to auto-load all. Call "
                "load_tools with specific tool names from expanded_servers or "
                "search them with discover_tools."
            )
        elif already and not unknown and not failed:
            result["note"] = (
                "Requested tools are already visible and callable in this turn "
                "(no reload needed)."
            )
        else:
            result["note"] = "No new tools were loaded."
        return json.dumps(result, ensure_ascii=False)

    async def _unload(self, args: Mapping[str, Any]) -> str:
        unloaded: list[str] = []
        always_visible: list[str] = []
        not_loaded: list[str] = []
        for name in self._normalize_names(args):
            if name in self.core_names or name in DISCOVERY_TOOL_NAMES:
                always_visible.append(name)
                continue
            if name in self.loaded:
                self.loaded.remove(name)
                unloaded.append(name)
            else:
                not_loaded.append(name)
        if unloaded and self.on_loaded_change is not None:
            try:
                await self.on_loaded_change(self.loaded_names)
            except Exception:
                logger.warning(
                    "Failed to persist discovered tool selection",
                    exc_info=True,
                )
        result: dict[str, Any] = {
            "unloaded": unloaded,
            "currently_loaded": list(self.loaded),
        }
        if always_visible:
            result["always_visible"] = always_visible
        if not_loaded:
            result["not_loaded"] = not_loaded
        result["note"] = (
            "Unloaded tools are no longer declared; load them again before "
            "calling them."
            if unloaded
            else "No tools were unloaded."
        )
        return json.dumps(result, ensure_ascii=False)


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def _score_entry(
    entry: ToolCatalogEntry,
    query: str,
    terms: list[str],
    primary_terms: list[str],
) -> int:
    if not terms:
        return 0
    query_lower = query.lower().strip()
    name_lower = entry.name.lower()
    if query_lower == name_lower:
        return 1000
    score = 0
    if query_lower and query_lower in name_lower:
        score += 50
    words = set(_name_words(entry.name))
    group_lower = entry.group.lower()
    description_lower = entry.search_description.lower()
    for term in terms:
        if term == name_lower:
            score += 100
        if term in name_lower:
            score += 10
            if term in words:
                score += 12
            elif any(word.startswith(term) for word in words):
                score += 6
            if name_lower.startswith(term):
                score += 8
        if term in group_lower:
            score += 4
        if term in description_lower:
            score += 2
    searchable = f"{name_lower} {group_lower} {description_lower}"
    hits = sum(1 for term in primary_terms if term in searchable)
    if primary_terms:
        if hits == len(primary_terms):
            score += 25
        elif hits * 2 >= len(primary_terms):
            score += 10
    return score


def _meta_tool_schema(discoverable: int, servers: int) -> dict[str, Any]:
    server_note = f" across {servers} tool sources" if servers else ""
    return {
        "type": "function",
        "function": {
            "name": DISCOVER_TOOLS_TOOL,
            "description": (
                "Search the tools this agent is authorized to use. "
                f"{discoverable} additional tools are available{server_note} "
                "beyond the always-visible ones. Use short capability keywords "
                "(for example 'calendar', 'issue tracker', 'send email'). "
                "Omit the query to list the full catalog page by page. Returns "
                "names, short descriptions and parameter names. Load matches "
                "with load_tools before calling them."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "Capability or tool keywords. Omit or leave empty "
                            "to list every discoverable tool."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": f"Maximum results per page (1-{MAX_SEARCH_LIMIT}).",
                        "minimum": 1,
                        "maximum": MAX_SEARCH_LIMIT,
                    },
                    "offset": {
                        "type": "integer",
                        "description": (
                            "Pagination offset; continue with next_offset from "
                            "the previous result."
                        ),
                        "minimum": 0,
                    },
                    "loaded_only": {
                        "type": "boolean",
                        "description": (
                            "When true, list only tools currently loaded for "
                            "this run."
                        ),
                    },
                },
                "required": [],
            },
        },
    }


def _load_tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": LOAD_TOOLS_TOOL,
            "description": (
                "Load tools returned by discover_tools by exact name so they "
                "become callable on the next turn. Loading only exposes tools "
                "the agent was already authorized to use. When the loaded "
                "limit is reached, the least recently used tool is evicted."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Exact tool names from discover_tools.",
                    }
                },
                "required": ["names"],
            },
        },
    }


def _unload_tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": UNLOAD_TOOLS_TOOL,
            "description": (
                "Unload loaded tools by exact name to free tool slots. "
                "Always-visible tools cannot be unloaded; unloaded tools must "
                "be loaded again before they can be called."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Loaded tool names to unload.",
                    }
                },
                "required": ["names"],
            },
        },
    }


async def _custom_tool_denials(agent: Any, user_id: Any) -> set[str]:
    """Schema names of configured custom tools the caller may not use.

    MCP definitions are already authorized while their tools are listed, but
    custom tools are listed straight from the Agent configuration. The same
    canonical boundary used before execution decides whether their metadata
    may enter the catalog. Unknown/disabled rows contribute no schema anyway.
    """
    if agent is None or not user_id:
        return set()
    configs = [
        config
        for config in (getattr(agent, "tools_config", None) or [])
        if isinstance(config, Mapping)
        and config.get("type") == "custom"
        and config.get("tool_id")
    ]
    if not configs:
        return set()

    from app.models.tool import Tool
    from app.models.user import User
    from app.schemas.response import BusinessError
    from app.services.tool_context import (
        coerce_execution_entrypoint,
        current_tool_identity,
    )
    from app.services.tool_execution import ToolCallContext, authorize_tool_context

    team_id = getattr(agent, "team_id", None)
    actor = await User.get_or_none(id=user_id)
    runtime = current_tool_identity()
    denied: set[str] = set()
    for config in configs:
        tool = await Tool.get_or_none(id=config["tool_id"], is_enabled=True)
        if tool is None:
            continue
        schema_name = f"custom_{tool.name}"
        if team_id is None or actor is None:
            # No team context means the execution boundary itself rejects the
            # call; keep the schema out of the prompt as well.
            denied.add(schema_name)
            continue
        context = ToolCallContext(
            actor=actor,
            team_id=team_id,
            entrypoint=coerce_execution_entrypoint(
                runtime.entrypoint if runtime else None
            ),
            entrypoint_id=runtime.entrypoint_id if runtime else None,
            interactive=bool(runtime.interactive) if runtime else False,
        )
        try:
            await authorize_tool_context(tool, context)
        except BusinessError:
            denied.add(schema_name)
        except Exception:
            logger.warning(
                "Custom tool authorization check failed for %s",
                schema_name,
                exc_info=True,
            )
            denied.add(schema_name)
    return denied


async def build_tool_discovery(
    tools: Sequence[Any] | None,
    *,
    loaded_names: Sequence[str] | None = None,
    factory: Callable[[dict[str, Any]], Any] | None = None,
    agent: Any = None,
    user_id: Any = None,
    min_discoverable: int = DEFAULT_MIN_DISCOVERABLE_TOOLS,
    schema_token_budget: int = DEFAULT_SCHEMA_TOKEN_BUDGET,
    enabled: bool = True,
) -> ToolDiscoveryState | None:
    """Build discovery state for an already-loaded authorized tool list.

    Returns ``None`` when discovery is disabled, the catalog is small enough
    that hiding schemas buys nothing, or a catalog tool would collide with a
    discovery tool name (fail closed instead of shadowing it).
    """
    if not enabled or not tools:
        return None

    bilingual_labels = _platform_bilingual_labels()
    entries: dict[str, ToolCatalogEntry] = {}
    for order, tool in enumerate(tools):
        name = _function_name(tool)
        if not name or name in entries:
            continue
        if name in DISCOVERY_TOOL_NAMES:
            logger.warning(
                "Tool discovery disabled: agent tool %s collides with a "
                "discovery tool name",
                name,
            )
            return None
        function = _function_dict(tool)
        raw_description = " ".join(str(function.get("description") or "").split())
        description = _short_description(raw_description)
        search_description = _build_search_description(
            name, raw_description, bilingual_labels
        )
        group = _source_label(name)
        ordered_params, mandatory_params, param_types = _parameter_metadata(
            function.get("parameters")
        )
        entries[name] = ToolCatalogEntry(
            name=name,
            description=description,
            search_description=search_description,
            group=group,
            required_parameters=ordered_params,
            mandatory_parameters=mandatory_params,
            parameter_types=param_types,
            raw=tool,
            order=order,
        )

    denied: set[str] = set()
    if agent is not None and user_id is not None:
        try:
            denied = await _custom_tool_denials(agent, user_id)
        except Exception:
            # A failed authorization check must not widen the catalog: hide
            # every configured custom schema rather than guess.
            logger.warning(
                "Custom tool authorization check failed; hiding custom tools",
                exc_info=True,
            )
            denied = {name for name in entries if name.startswith("custom_")}
        denied &= entries.keys()
        for name in denied:
            entries.pop(name, None)

    always_visible_names = CORE_TOOL_NAMES.union(
        (tool.name for tool in tool_registry.get_all_tools()),
        (tool.name for tool in tool_registry.get_sandbox_tool_infos()),
        (tool["name"] for tool in get_memory_tools()),
    )
    discoverable = [
        entry for name, entry in entries.items() if name not in always_visible_names
    ]
    from app.services.colsland_bot import is_colsland_bot_agent

    is_bot = agent is not None and is_colsland_bot_agent(agent)
    effective_min_discoverable = 0 if is_bot else min_discoverable

    # A denied custom tool must never be exposed even if hiding it would drop
    # the catalog below the normal activation threshold: enter discovery mode
    # so the visible list is built from the filtered catalog.
    if not denied and (
        not discoverable
        or (
            not is_bot
            and len(discoverable) <= effective_min_discoverable
            and estimate_tool_schema_tokens(tools) <= schema_token_budget
        )
    ):
        return None

    core_names = tuple(name for name in entries if name in always_visible_names)
    resolved_factory = factory or (lambda schema: schema)
    meta_schemas = [
        _meta_tool_schema(len(discoverable), _source_count(discoverable)),
        _load_tool_schema(),
        _unload_tool_schema(),
    ]
    lazy_loaders: dict[str, Callable[[], Awaitable[list[Any]]]] = {}
    lazy_prefix_loaders: dict[str, str] = {}
    if is_bot:
        from app.services.colsland_bot_tools import build_colsland_bot_lazy_mcp_loaders

        lazy_loaders, lazy_prefix_loaders = await build_colsland_bot_lazy_mcp_loaders(
            agent, user_id=user_id
        )

    state = ToolDiscoveryState(
        catalog=entries,
        core_names=core_names,
        meta_tools=[resolved_factory(schema) for schema in meta_schemas],
        lazy_loaders=lazy_loaders,
        lazy_prefix_loaders=lazy_prefix_loaders,
        entry_factory=resolved_factory,
    )

    # On run resume, lazily hydrate only the MCP server(s) matching persisted names.
    hydrated_placeholders: set[str] = set()
    if lazy_prefix_loaders and loaded_names:
        for raw_name in loaded_names:
            if not isinstance(raw_name, str):
                continue
            candidate = raw_name.strip()
            if not candidate or candidate in state.catalog:
                continue
            best_placeholder = None
            best_len = -1
            for prefix, placeholder in lazy_prefix_loaders.items():
                if candidate.startswith(prefix) and len(prefix) > best_len:
                    best_placeholder = placeholder
                    best_len = len(prefix)
            if best_placeholder and best_placeholder not in hydrated_placeholders:
                hydrated_placeholders.add(best_placeholder)
                await state._expand_lazy(best_placeholder)

    seen: set[str] = set()
    for name in loaded_names or []:
        if not isinstance(name, str):
            continue
        candidate = name.strip()
        if (
            not candidate
            or candidate in seen
            or candidate in core_names
            or candidate not in state.catalog
        ):
            continue
        if len(state.loaded) >= state.max_loaded:
            break
        seen.add(candidate)
        state.loaded.append(candidate)
    return state


def _source_count(discoverable: Sequence[ToolCatalogEntry]) -> int:
    return len({entry.group for entry in discoverable})
