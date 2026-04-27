"""Domain-pack loader.

Packs live under ``<domains_root>/<DOMAIN>/`` and contain:
- ``pack.yaml`` — declares ``name``, ``description``, and ``allow_list``.
- ``prompts.py`` — five module-level string constants.
- ``seeds/{knowledge_base.json, knowledge_graph.json, operational/*.json}``.

The active pack is normally selected by the ``DOMAIN`` env var via :class:`Settings`,
but :func:`get_active_pack` also accepts an explicit ``domain=`` argument so the
web server can resolve a pack per HTTP request without mutating process env.
Packs are cached per distinct name. Clear the cache
(``get_active_pack.cache_clear()``) in tests that mutate ``DOMAIN`` at runtime
or rewrite a pack on disk.
"""
from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from .config import get_settings

log = logging.getLogger(__name__)


class DomainPackError(RuntimeError):
    """Raised when the active domain pack is missing or malformed."""


@dataclass(frozen=True)
class PromptBundle:
    supervisor: str
    reasoning: str
    data: str
    search: str
    writing: str


@dataclass(frozen=True)
class DomainPack:
    name: str
    description: str
    allow_list: frozenset[str]
    seeds_dir: Path
    prompts: PromptBundle


_REQUIRED_PROMPTS = (
    "SUPERVISOR_PROMPT",
    "REASONING_PROMPT",
    "DATA_PROMPT",
    "SEARCH_PROMPT",
    "WRITING_PROMPT",
)

_REQUIRED_YAML_KEYS = ("name", "description", "allow_list")


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise DomainPackError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise DomainPackError(f"{path} must contain a mapping at the top level")
    for key in _REQUIRED_YAML_KEYS:
        if key not in data:
            raise DomainPackError(f"{path} is missing required key '{key}'")
    if not isinstance(data["allow_list"], list):
        raise DomainPackError(f"{path}: allow_list must be a YAML list")
    return data


def _load_prompts(path: Path, pack_name: str) -> PromptBundle:
    module_name = f"agentic_ai._domain_packs.{pack_name}_prompts"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise DomainPackError(f"could not load {path} as a Python module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # pragma: no cover - surfaced to user with context
        raise DomainPackError(f"error importing {path}: {exc}") from exc
    missing = [c for c in _REQUIRED_PROMPTS if not hasattr(module, c)]
    if missing:
        raise DomainPackError(
            f"{path} is missing required prompt constant(s): {', '.join(missing)}"
        )
    return PromptBundle(
        supervisor=str(module.SUPERVISOR_PROMPT),
        reasoning=str(module.REASONING_PROMPT),
        data=str(module.DATA_PROMPT),
        search=str(module.SEARCH_PROMPT),
        writing=str(module.WRITING_PROMPT),
    )


_VALID_NAME_RE = __import__("re").compile(r"^[A-Za-z0-9_-]+$")


def _validate_name(name: str) -> None:
    if not name or not _VALID_NAME_RE.match(name):
        raise DomainPackError(
            f"invalid domain name {name!r}; must match [A-Za-z0-9_-]+ (no path separators)"
        )


@lru_cache(maxsize=16)
def _load_pack(name: str) -> DomainPack:
    """Inner cache keyed on the resolved (non-None) pack name."""
    s = get_settings()
    _validate_name(name)
    pack_dir = (s.domains_root / name).resolve()
    if not pack_dir.is_dir():
        raise DomainPackError(
            f"domain pack '{name}' not found under {s.domains_root} "
            f"(resolved to {pack_dir})"
        )
    pack_yaml = pack_dir / "pack.yaml"
    prompts_py = pack_dir / "prompts.py"
    if not pack_yaml.is_file():
        raise DomainPackError(f"{pack_yaml} is missing (required for domain pack)")
    if not prompts_py.is_file():
        raise DomainPackError(f"{prompts_py} is missing (required for domain pack)")

    meta = _load_yaml(pack_yaml)
    prompts = _load_prompts(prompts_py, pack_name=name)
    return DomainPack(
        name=str(meta["name"]),
        description=str(meta["description"]),
        allow_list=frozenset(str(x) for x in meta["allow_list"]),
        seeds_dir=pack_dir / "seeds",
        prompts=prompts,
    )


def get_active_pack(domain: str | None = None) -> DomainPack:
    """Load and cache a domain pack by name.

    ``domain=None`` resolves to ``Settings.domain`` (env-driven default) — the
    backward-compatible path used by the CLI and worker. An explicit ``domain``
    argument bypasses the env and is cached independently so a multi-domain
    server can hold several packs simultaneously. The cache key is the
    resolved name, so no-arg and explicit-arg calls with the same result
    target share the same cached object.
    """
    name = domain if domain is not None else get_settings().domain
    return _load_pack(name)


# Re-expose cache_clear so existing test fixtures keep working after the
# internal move from a decorator on the public function to a private helper.
get_active_pack.cache_clear = _load_pack.cache_clear  # type: ignore[attr-defined]


def get_prompts(domain: str | None = None) -> PromptBundle:
    """Shortcut for the active (or named) pack's :class:`PromptBundle`."""
    return get_active_pack(domain).prompts


def list_available() -> list[dict[str, str]]:
    """Return metadata for every loadable pack under ``DOMAINS_ROOT``.

    Each entry is ``{"name": <dir>, "description": <pack.yaml description>}``.
    Pack directories that cannot be loaded (malformed YAML, missing prompts.py,
    missing required keys) are silently skipped with a warning logged — the
    caller (e.g. ``GET /domains``) must never crash because one pack on disk is
    broken.
    """
    s = get_settings()
    root = s.domains_root
    if not root.is_dir():
        return []
    out: list[dict[str, str]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        name = entry.name
        if name.startswith(".") or name.startswith("_"):
            continue
        try:
            _validate_name(name)
            pack = _load_pack(name)
        except DomainPackError as exc:
            log.warning("skipping malformed pack %r: %s", name, exc)
            continue
        out.append({"name": name, "description": pack.description})
    return out


def db_for(domain: str | None = None) -> str:
    """Compute the MongoDB database name for ``domain``.

    When ``domain`` is ``None`` (CLI / worker path), returns ``Settings.mongodb_db``
    verbatim — preserves the single-domain install's existing DB name. When an
    explicit ``domain`` is passed (web server path), appends the pack name as a
    suffix: ``<prefix>_<domain>``. The prefix is ``Settings.mongodb_db`` with any
    trailing underscore stripped so ``MONGODB_DB=agentic_ai`` yields
    ``agentic_ai_finance`` and ``MONGODB_DB=agentic_ai_`` yields the same.
    """
    s = get_settings()
    if domain is None:
        return s.mongodb_db
    _validate_name(domain)
    prefix = (s.mongodb_db or "agentic_ai").rstrip("_")
    return f"{prefix}_{domain}"
