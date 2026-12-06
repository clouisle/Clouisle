"""Plugin discovery for the five extension groups.

A configured component name resolves in exactly one place: the built-in
registry of the caller (CLI) or an installed distribution's entry point. There
is no dynamic ``pip install``, no working-directory scan and no arbitrary
module path in configuration. Several distributions declaring the same name,
a name missing from the installed set, a wrong API version and a factory
failure all raise :class:`PluginError` instead of falling back to discovery
order.

Third-party entry points are trusted Python code. They are not a sandbox.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import PluginError
from .types import JsonValue

API_VERSION = 1

GROUP_MODELS = "clouisle_harness.models"
GROUP_TOOLS = "clouisle_harness.tools"
GROUP_CONTEXTS = "clouisle_harness.contexts"
GROUP_OBSERVERS = "clouisle_harness.observers"
GROUP_CHECKPOINTS = "clouisle_harness.checkpoints"

GROUPS = (
    GROUP_MODELS,
    GROUP_TOOLS,
    GROUP_CONTEXTS,
    GROUP_OBSERVERS,
    GROUP_CHECKPOINTS,
)

_REQUIRED_METHODS: dict[str, tuple[str, ...]] = {
    GROUP_MODELS: ("stream", "complete"),
    GROUP_TOOLS: ("tools", "execute"),
    GROUP_CONTEXTS: ("prepare",),
    GROUP_OBSERVERS: ("on_event",),
    GROUP_CHECKPOINTS: ("save", "load", "consume"),
}


@dataclass(slots=True, frozen=True)
class Plugin:
    """Value returned by a plugin entry point."""

    api_version: int
    factory: Callable[[Mapping[str, JsonValue]], object]
    secret_keys: Sequence[str] = ()
    non_secret_keys: Sequence[str] = ()


@dataclass(slots=True, frozen=True)
class ComponentIdentity:
    """Non-secret identity recorded in a checkpoint."""

    group: str
    name: str
    distribution: str
    version: str
    config_fingerprint: str

    def as_plugin_id(self) -> str:
        return (
            f"{self.group}:{self.name}@{self.distribution}=={self.version}"
            f"#{self.config_fingerprint}"
        )


_SECRET_EXACT_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "api_token",
        "auth_header",
        "auth_token",
        "authorization",
        "bearer",
        "bearer_token",
        "client_secret",
        "id_token",
        "oauth_token",
        "passwd",
        "password",
        "private_key",
        "refresh_token",
        "secret",
        "session_token",
        "signing_key",
        "token",
    }
)
_SECRET_KEY_SUFFIXES = (
    "_access_token",
    "_api_key",
    "_apikey",
    "_api_token",
    "_auth_header",
    "_auth_token",
    "_bearer_token",
    "_client_secret",
    "_id_token",
    "_oauth_token",
    "_passwd",
    "_password",
    "_private_key",
    "_refresh_token",
    "_secret",
    "_secret_key",
    "_secret_token",
    "_session_token",
    "_signing_key",
    "_token",
)
_NON_SECRET_EXACT_KEYS = frozenset(
    {
        "bos_token",
        "budget_token",
        "context_token",
        "eos_token",
        "input_token",
        "max_token",
        "min_token",
        "output_token",
        "pad_token",
        "stop_token",
    }
)
_AUTH_MAPPING_CREDENTIAL_KEYS = frozenset(
    {
        "credential",
        "credentials",
        "header",
        "key",
        "value",
    }
)


def _normalize_key_name(key: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).replace("-", "_").lower()


def _is_secret_key(
    key: str,
    item: Any = None,
    *,
    extra_secret_keys: frozenset[str] = frozenset(),
    extra_non_secret_keys: frozenset[str] = frozenset(),
    in_authorization: bool = False,
) -> bool:
    normalized = _normalize_key_name(key)
    if normalized in extra_secret_keys or key.lower() in extra_secret_keys:
        return True
    if normalized in extra_non_secret_keys or key.lower() in extra_non_secret_keys:
        return False
    # Structured `authorization` tables (e.g. policy maps or scheme/value dicts)
    # are recursed into so policy fields stay visible while credential fields
    # (including `value`, `credentials`, `token`, etc.) are redacted.
    if normalized == "authorization" and isinstance(item, Mapping):
        return False
    if in_authorization and normalized in _AUTH_MAPPING_CREDENTIAL_KEYS:
        return True
    if normalized in _NON_SECRET_EXACT_KEYS:
        return False
    return normalized in _SECRET_EXACT_KEYS or normalized.endswith(_SECRET_KEY_SUFFIXES)


def _non_secret_config(
    value: Any,
    *,
    extra_secret_keys: frozenset[str] = frozenset(),
    extra_non_secret_keys: frozenset[str] = frozenset(),
    in_authorization: bool = False,
) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _non_secret_config(
                item,
                extra_secret_keys=extra_secret_keys,
                extra_non_secret_keys=extra_non_secret_keys,
                in_authorization=in_authorization
                or _normalize_key_name(str(key)) == "authorization",
            )
            for key, item in value.items()
            if not _is_secret_key(
                str(key),
                item,
                extra_secret_keys=extra_secret_keys,
                extra_non_secret_keys=extra_non_secret_keys,
                in_authorization=in_authorization,
            )
        }
    if isinstance(value, (list, tuple)):
        return [
            _non_secret_config(
                item,
                extra_secret_keys=extra_secret_keys,
                extra_non_secret_keys=extra_non_secret_keys,
                in_authorization=in_authorization,
            )
            for item in value
        ]
    return value


def config_fingerprint(
    config: Mapping[str, JsonValue] | None,
    *,
    secret_keys: Sequence[str] = (),
    non_secret_keys: Sequence[str] = (),
) -> str:
    """Stable non-secret hash of a component's configuration."""
    normalized_extras = frozenset(
        item
        for raw in secret_keys
        for item in (raw.lower(), _normalize_key_name(raw))
        if item
    )
    normalized_non_secrets = frozenset(
        item
        for raw in non_secret_keys
        for item in (raw.lower(), _normalize_key_name(raw))
        if item
    )
    payload = json.dumps(
        _non_secret_config(
            dict(config or {}),
            extra_secret_keys=normalized_extras,
            extra_non_secret_keys=normalized_non_secrets,
        ),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def discover_entry_points(group: str) -> list[Any]:
    """Installed entry points for one group (not loaded)."""
    if group not in GROUPS:
        raise PluginError(f"unknown plugin group: {group}")
    from importlib.metadata import entry_points

    discovered = entry_points(group=group)
    return sorted(discovered, key=lambda item: (item.name, item.value))


def _distribution_of(entry_point: Any) -> tuple[str, str]:
    dist = getattr(entry_point, "dist", None)
    if dist is None:
        return ("unknown", "0")
    name = str(
        getattr(dist, "name", "") or getattr(dist, "metadata", {}).get("Name", "")
    )
    version = str(getattr(dist, "version", "") or "0")
    return (name or "unknown", version)


def _validate_component(group: str, component: object) -> None:
    for name in _REQUIRED_METHODS[group]:
        if not callable(getattr(component, name, None)):
            raise PluginError(
                f"{group} plugin does not implement required method {name!r}"
            )


def load_plugin(
    group: str,
    name: str,
    config: Mapping[str, JsonValue] | None = None,
) -> tuple[object, ComponentIdentity]:
    """Load exactly one configured plugin and validate it."""
    if group not in GROUPS:
        raise PluginError(f"unknown plugin group: {group}")
    matches = [item for item in discover_entry_points(group) if item.name == name]
    if not matches:
        raise PluginError(
            f"no installed {group} plugin named {name!r} (group {group!r})"
        )
    if len(matches) > 1:
        distributions = ", ".join(
            f"{_distribution_of(item)[0]}=={_distribution_of(item)[1]}"
            for item in matches
        )
        raise PluginError(
            f"{group} name {name!r} is declared by several distributions: "
            f"{distributions}"
        )
    entry_point = matches[0]
    distribution, version = _distribution_of(entry_point)
    try:
        loaded = entry_point.load()
    except Exception as exc:  # pragma: no cover - defensive, plugins are code
        raise PluginError(
            f"failed to import {group} plugin {name!r} from {distribution}: {exc}"
        ) from exc
    if not isinstance(loaded, Plugin):
        raise PluginError(
            f"{group} plugin {name!r} must return Plugin(api_version=1, factory=...)"
        )
    if loaded.api_version != API_VERSION:
        raise PluginError(
            f"{group} plugin {name!r} has api_version {loaded.api_version}, "
            f"expected {API_VERSION}"
        )
    if not callable(loaded.factory):
        raise PluginError(f"{group} plugin {name!r} has no callable factory")
    fingerprint = config_fingerprint(
        config,
        secret_keys=loaded.secret_keys,
        non_secret_keys=loaded.non_secret_keys,
    )
    factory_config = copy.deepcopy(dict(config or {}))
    try:
        component = loaded.factory(factory_config)
    except Exception as exc:  # pragma: no cover - factory is caller code
        raise PluginError(f"{group} plugin {name!r} factory failed: {exc}") from exc
    _validate_component(group, component)
    identity = ComponentIdentity(
        group=group,
        name=name,
        distribution=distribution,
        version=version,
        config_fingerprint=fingerprint,
    )
    return component, identity


__all__ = [
    "API_VERSION",
    "ComponentIdentity",
    "GROUPS",
    "GROUP_CHECKPOINTS",
    "GROUP_CONTEXTS",
    "GROUP_MODELS",
    "GROUP_OBSERVERS",
    "GROUP_TOOLS",
    "Plugin",
    "config_fingerprint",
    "discover_entry_points",
    "load_plugin",
]
