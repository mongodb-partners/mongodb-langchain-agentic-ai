"""Domain-pack loader.

Packs live under ``<domains_root>/<DOMAIN>/`` and contain:
- ``pack.yaml`` — declares ``name``, ``description``, and ``allow_list``.
- ``prompts.py`` — five module-level string constants.
- ``seeds/{knowledge_base.json, knowledge_graph.json, operational/*.json}``.

The active pack is selected by the ``DOMAIN`` env var via :class:`Settings`. Packs are
read once per process and cached. Clear the cache (e.g. ``get_active_pack.cache_clear()``)
in tests that mutate ``DOMAIN`` at runtime.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from .config import get_settings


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


@lru_cache(maxsize=1)
def get_active_pack() -> DomainPack:
    s = get_settings()
    pack_dir = (s.domains_root / s.domain).resolve()
    if not pack_dir.is_dir():
        raise DomainPackError(
            f"domain pack '{s.domain}' not found under {s.domains_root} "
            f"(resolved to {pack_dir})"
        )
    pack_yaml = pack_dir / "pack.yaml"
    prompts_py = pack_dir / "prompts.py"
    if not pack_yaml.is_file():
        raise DomainPackError(f"{pack_yaml} is missing (required for domain pack)")
    if not prompts_py.is_file():
        raise DomainPackError(f"{prompts_py} is missing (required for domain pack)")

    meta = _load_yaml(pack_yaml)
    prompts = _load_prompts(prompts_py, pack_name=s.domain)
    return DomainPack(
        name=str(meta["name"]),
        description=str(meta["description"]),
        allow_list=frozenset(str(x) for x in meta["allow_list"]),
        seeds_dir=pack_dir / "seeds",
        prompts=prompts,
    )


def get_prompts() -> PromptBundle:
    """Shortcut for the active pack's :class:`PromptBundle`."""
    return get_active_pack().prompts
