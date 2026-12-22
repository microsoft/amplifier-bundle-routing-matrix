"""Behavioral routing invariants across all shipped matrices.

Replaces the legacy 927-line pre-knob-consistency golden snapshot with direct,
readable behavioral checks covering:
- Full-roster resolution of every declared role in every shipped matrix
- Ordered role-list fallback semantics
- Cold-resolution invariance for preset-bearing matrices (knob consistency is
  strictly opt-in and changes nothing without a caller context)
- Image-role controller validity and chat-path isolation
- Cross-provider and single-provider priority ordering invariants
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
ROUTING_DIR = REPO_ROOT / "routing"

sys.path.insert(0, str(REPO_ROOT / "modules" / "hooks-routing"))

from amplifier_foundation.model_patterns import is_glob_pattern  # noqa: E402
from amplifier_module_hooks_routing.knob_consistency import (  # noqa: E402
    parse_preset,
)
from amplifier_module_hooks_routing.matrix_loader import (  # noqa: E402
    provider_module_allowlist,
    validate_matrix,
    validate_matrix_inert_config,
)
from amplifier_module_hooks_routing.resolver import (  # noqa: E402
    resolve_model_role,
)

SHIPPED_MATRICES = sorted(p.name for p in ROUTING_DIR.glob("*.yaml"))

# Synthetic multi-provider roster spanning current (Dec 2026) and fallback models.
FULL_INVENTORY: dict[str, list[str]] = {
    "anthropic": [
        "claude-opus-5-6",
        "claude-opus-5-5",
        "claude-sonnet-5-6",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
        "claude-haiku-4-5",
    ],
    "openai": [
        "gpt-6.3-astra",
        "gpt-6.2-astra",
        "gpt-6.2-sol",
        "gpt-6-luna",
    ],
    "openai-chatgpt": [
        "gpt-6.3-astra",
        "gpt-6.2-astra",
        "gpt-6.2-sol",
        "gpt-6-luna",
    ],
    "gemini": [
        "gemini-4-neon",
        "gemini-4-argon",
        "gemini-4-hydrogen",
        "gemini-3.1-pro-preview",
        "gemini-3.8-flash",
        "gemini-3.1-flash-lite",
    ],
    "github-copilot": [
        "claude-opus-5.5",
        "claude-sonnet-5.5",
        "claude-haiku-5.5",
        "gpt-6.2-sol",
        "gpt-6-luna",
    ],
    "ollama": [
        "qwen3.6-35b",
        "llama4-70b",
    ],
}

PRESET_BEARING = {"openai.yaml", "openai-api.yaml", "openai-chatgpt.yaml"}

SINGLE_PROVIDER_FAMILIES: dict[str, set[str]] = {
    "anthropic.yaml": {"anthropic"},
    "copilot.yaml": {"github-copilot"},
    "gemini.yaml": {"gemini"},
    "ollama.yaml": {"ollama"},
    "openai.yaml": {"openai", "openai-chatgpt"},
    "openai-api.yaml": {"openai"},
    "openai-chatgpt.yaml": {"openai-chatgpt"},
}

EXPECTED_IMAGE_CONTROLLERS: dict[str, tuple[str, str]] = {
    "balanced.yaml": ("openai", "gpt-6.2-sol"),
    "quality.yaml": ("openai", "gpt-6.3-astra"),
    "economy.yaml": ("openai", "gpt-6-luna"),
    "gemini.yaml": ("gemini", "gemini-3.1-pro-preview"),
    "openai.yaml": ("openai", "gpt-6.2-sol"),
    "openai-api.yaml": ("openai", "gpt-6.2-sol"),
}


def _load_matrix(matrix_name: str) -> dict[str, Any]:
    return yaml.safe_load((ROUTING_DIR / matrix_name).read_text(encoding="utf-8")) or {}


def _fake_host(
    inventory: dict[str, list[str]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    roster = inventory if inventory is not None else FULL_INVENTORY
    providers: dict[str, Any] = {}
    specs: list[dict[str, Any]] = []
    for name, models in roster.items():
        provider = MagicMock()
        provider.list_models = AsyncMock(return_value=list(models))
        providers[name] = provider
        specs.append({"module": f"provider-{name}", "instance_id": name, "config": {}})
    coordinator = SimpleNamespace(config={"providers": specs})
    return coordinator, providers


@pytest.mark.parametrize("matrix_name", SHIPPED_MATRICES, ids=lambda n: n.removesuffix(".yaml"))
def test_every_declared_role_resolves_to_a_concrete_model(matrix_name: str) -> None:
    """Every role in every shipped matrix resolves cleanly to a concrete model."""
    data = _load_matrix(matrix_name)
    assert validate_matrix(data) == []
    assert validate_matrix_inert_config(data) == []

    roles = data.get("roles") or {}
    assert {"general", "fast"} <= set(roles)

    async def _check() -> None:
        coordinator, providers = _fake_host()
        for role_name in roles:
            resolved = await resolve_model_role(
                [role_name], roles, providers, coordinator=coordinator
            )
            assert len(resolved) == 1, f"{matrix_name}/{role_name} resolved to {resolved!r}"
            entry = resolved[0]
            assert entry["provider"] in providers
            assert entry["model"] and not is_glob_pattern(entry["model"]), (
                f"{matrix_name}/{role_name} left unexpanded glob: {entry['model']!r}"
            )
            assert isinstance(entry["config"], dict)
            # Ordinary chat resolution never leaks native image_generation knobs.
            assert "image_generation" not in entry["config"]

    asyncio.run(_check())


@pytest.mark.parametrize("matrix_name", SHIPPED_MATRICES, ids=lambda n: n.removesuffix(".yaml"))
def test_ordered_role_fallback_resolves_first_available_role(matrix_name: str) -> None:
    """An unknown leading role falls through to the next declared role."""
    roles = _load_matrix(matrix_name).get("roles") or {}

    async def _check() -> None:
        coordinator, providers = _fake_host()
        fallback = await resolve_model_role(
            ["nonexistent-role", "reasoning", "general"],
            roles,
            providers,
            coordinator=coordinator,
        )
        expected_role = "reasoning" if "reasoning" in roles else "general"
        direct = await resolve_model_role(
            [expected_role], roles, providers, coordinator=coordinator
        )
        assert fallback == direct

    asyncio.run(_check())


@pytest.mark.parametrize("matrix_name", SHIPPED_MATRICES, ids=lambda n: n.removesuffix(".yaml"))
def test_preset_is_strictly_opt_in_without_caller_context(matrix_name: str) -> None:
    """Knob consistency changes nothing during cold resolution (caller_context=None)."""
    data = _load_matrix(matrix_name)
    roles = data.get("roles") or {}
    parsed = parse_preset(data)

    if matrix_name not in PRESET_BEARING:
        assert parsed is None, f"{matrix_name} unexpectedly carries a preset block"
        return

    assert parsed is not None, f"{matrix_name} ships a preset block that parse_preset() dropped"

    async def _resolve_all(preset: Any) -> dict[str, Any]:
        coordinator, providers = _fake_host()
        return {
            role_name: await resolve_model_role(
                [role_name],
                roles,
                providers,
                coordinator=coordinator,
                preset=preset,
                caller_context=None,
            )
            for role_name in roles
        }

    without_preset = asyncio.run(_resolve_all(None))
    with_preset = asyncio.run(_resolve_all(parsed))
    assert with_preset == without_preset


@pytest.mark.parametrize(
    ("matrix_name", "expected"),
    sorted(EXPECTED_IMAGE_CONTROLLERS.items()),
    ids=lambda item: item if isinstance(item, str) else f"{item[0]}/{item[1]}",
)
def test_image_role_resolves_to_valid_controller_and_exposes_operation_config(
    matrix_name: str, expected: tuple[str, str]
) -> None:
    """image-gen selects a supported controller and surfaces image_generation only to operation callers."""
    roles = _load_matrix(matrix_name).get("roles") or {}
    expected_provider, expected_model = expected

    async def _check() -> None:
        coordinator, providers = _fake_host()
        chat_result = await resolve_model_role(
            ["image-gen"], roles, providers, coordinator=coordinator
        )
        assert len(chat_result) == 1
        assert chat_result[0]["provider"] == expected_provider
        assert chat_result[0]["model"] == expected_model
        assert "image_generation" not in chat_result[0]["config"]

        seen_operation_configs: list[dict[str, Any]] = []

        async def _accept(candidate: dict[str, Any]) -> bool:
            seen_operation_configs.append(candidate["config"])
            return True

        op_result = await resolve_model_role(
            ["image-gen"],
            roles,
            providers,
            coordinator=coordinator,
            candidate_accept=_accept,
        )
        assert op_result[0]["provider"] == expected_provider
        assert op_result[0]["model"] == expected_model
        assert "image_generation" in op_result[0]["config"]
        assert seen_operation_configs == [op_result[0]["config"]]

    asyncio.run(_check())


@pytest.mark.parametrize(
    ("matrix_name", "allowed_providers"),
    sorted(SINGLE_PROVIDER_FAMILIES.items()),
    ids=lambda item: item if isinstance(item, str) else "+".join(sorted(item)),
)
def test_single_provider_matrices_stay_within_their_family(
    matrix_name: str, allowed_providers: set[str]
) -> None:
    """Single-provider matrices never escape to another provider family."""
    data = _load_matrix(matrix_name)
    roles = data.get("roles") or {}
    allowlist = provider_module_allowlist(data)

    async def _check() -> None:
        coordinator, providers = _fake_host()
        for role_name in roles:
            resolved = await resolve_model_role(
                [role_name],
                roles,
                providers,
                coordinator=coordinator,
                provider_module_allowlist=allowlist,
            )
            assert resolved[0]["provider"] in allowed_providers, (
                f"{matrix_name}/{role_name} routed to {resolved[0]['provider']!r}, "
                f"expected one of {sorted(allowed_providers)}"
            )

    asyncio.run(_check())


def _effort_or_thinking(config: dict[str, Any]) -> str | None:
    """Return the declared reasoning_effort or Gemini thinking_level, if any."""
    if "reasoning_effort" in config:
        return config["reasoning_effort"]
    extra = config.get("extra_request_params")
    if isinstance(extra, dict):
        thinking = extra.get("thinking_config")
        if isinstance(thinking, dict) and "thinking_level" in thinking:
            return thinking["thinking_level"]
    return None


@pytest.mark.parametrize(
    ("matrix_name", "expected_winners"),
    [
        (
            "balanced.yaml",
            {
                "general": ("gemini", "gemini-4-neon", "medium"),
                "vision": ("gemini", "gemini-4-neon", "medium"),
                "coding": ("anthropic", "claude-sonnet-5-6", "high"),
                "ui-coding": ("anthropic", "claude-sonnet-5-6", "high"),
                "security-audit": ("anthropic", "claude-opus-5-6", "high"),
                "reasoning": ("anthropic", "claude-opus-5-6", "high"),
                "critique": ("anthropic", "claude-opus-5-6", "xhigh"),
                "creative": ("anthropic", "claude-opus-5-6", "medium"),
                "writing": ("anthropic", "claude-opus-5-6", "medium"),
                "research": ("anthropic", "claude-opus-5-6", "high"),
                "critical-ops": ("anthropic", "claude-opus-5-6", "medium"),
                "fast": ("openai", "gpt-6-luna", "medium"),
            },
        ),
        (
            "quality.yaml",
            {
                "general": ("gemini", "gemini-4-neon", "high"),
                "vision": ("gemini", "gemini-4-neon", "high"),
                "fast": ("openai", "gpt-6.2-sol", "medium"),
                "coding": ("anthropic", "claude-opus-5-6", "high"),
                "ui-coding": ("anthropic", "claude-opus-5-6", "high"),
                "security-audit": ("anthropic", "claude-opus-5-6", "xhigh"),
                "reasoning": ("anthropic", "claude-opus-5-6", "xhigh"),
                "critique": ("anthropic", "claude-opus-5-6", "xhigh"),
                "creative": ("anthropic", "claude-opus-5-6", "high"),
                "writing": ("anthropic", "claude-opus-5-6", "high"),
                "research": ("anthropic", "claude-opus-5-6", "xhigh"),
                "critical-ops": ("anthropic", "claude-opus-5-6", "high"),
            },
        ),
        (
            "economy.yaml",
            {
                "general": ("openai", "gpt-6-luna", "medium"),
                "fast": ("openai", "gpt-6-luna", "medium"),
                "coding": ("openai", "gpt-6-luna", "medium"),
                "ui-coding": ("openai", "gpt-6-luna", "max"),
                "security-audit": ("openai", "gpt-6.2-sol", "high"),
                "reasoning": ("openai", "gpt-6.2-sol", "medium"),
                "critique": ("openai", "gpt-6.2-sol", "xhigh"),
                "creative": ("openai", "gpt-6.2-sol", "medium"),
                "writing": ("openai", "gpt-6.2-sol", "medium"),
                "research": ("openai", "gpt-6.2-sol", "medium"),
                "vision": ("gemini", "gemini-4-hydrogen", "low"),
                "critical-ops": ("openai", "gpt-6.2-sol", "medium"),
            },
        ),
    ],
    ids=["balanced", "quality", "economy"],
)
def test_multi_provider_priority_ordering_invariants(
    matrix_name: str, expected_winners: dict[str, tuple[str, str, str | None]]
) -> None:
    """Multi-provider matrices pick the intended top-ranked provider, model, and effort per role."""
    roles = _load_matrix(matrix_name).get("roles") or {}

    async def _check() -> None:
        coordinator, providers = _fake_host()
        for role_name, (
            expected_provider,
            expected_model,
            expected_effort,
        ) in expected_winners.items():
            resolved = await resolve_model_role(
                [role_name], roles, providers, coordinator=coordinator
            )
            actual = (
                resolved[0]["provider"],
                resolved[0]["model"],
                _effort_or_thinking(resolved[0]["config"]),
            )
            assert actual == (
                expected_provider,
                expected_model,
                expected_effort,
            ), f"{matrix_name}/{role_name}: got {resolved[0]!r}"

    asyncio.run(_check())


@pytest.mark.parametrize(
    ("matrix_name", "expected_winners"),
    [
        (
            "anthropic.yaml",
            {
                "general": ("anthropic", "claude-sonnet-5-6", "medium"),
                "fast": ("anthropic", "claude-haiku-5-5", None),
                "coding": ("anthropic", "claude-sonnet-5-6", "medium"),
                "ui-coding": ("anthropic", "claude-sonnet-5-6", "medium"),
                "security-audit": ("anthropic", "claude-sonnet-5-6", "high"),
                "reasoning": ("anthropic", "claude-opus-5-6", "high"),
                "critique": ("anthropic", "claude-sonnet-5-6", "xhigh"),
                "creative": ("anthropic", "claude-opus-5-6", "medium"),
                "writing": ("anthropic", "claude-opus-5-6", "medium"),
                "research": ("anthropic", "claude-opus-5-6", "high"),
                "vision": ("anthropic", "claude-sonnet-5-6", "medium"),
                "critical-ops": ("anthropic", "claude-opus-5-6", "medium"),
            },
        ),
        (
            "copilot.yaml",
            {
                "general": ("github-copilot", "claude-sonnet-5.5", "high"),
                "fast": ("github-copilot", "claude-haiku-5.5", None),
                "coding": ("github-copilot", "claude-opus-5.5", "xhigh"),
                "ui-coding": ("github-copilot", "claude-opus-5.5", "xhigh"),
                "security-audit": ("github-copilot", "gpt-6.2-sol", "xhigh"),
                "reasoning": ("github-copilot", "claude-opus-5.5", "max"),
                "critique": ("github-copilot", "claude-opus-5.5", "xhigh"),
                "creative": ("github-copilot", "claude-opus-5.5", "high"),
                "writing": ("github-copilot", "claude-opus-5.5", "high"),
                "research": ("github-copilot", "claude-opus-5.5", "high"),
                "vision": ("github-copilot", "claude-sonnet-5.5", "high"),
                "critical-ops": ("github-copilot", "claude-opus-5.5", "xhigh"),
            },
        ),
        (
            "gemini.yaml",
            {
                "general": ("gemini", "gemini-4-neon", "medium"),
                "fast": ("gemini", "gemini-4-hydrogen", "low"),
                "coding": ("gemini", "gemini-4-neon", "high"),
                "ui-coding": ("gemini", "gemini-4-neon", "high"),
                "security-audit": ("gemini", "gemini-4-argon", "xhigh"),
                "reasoning": ("gemini", "gemini-4-argon", "xhigh"),
                "critique": ("gemini", "gemini-4-argon", "xhigh"),
                "creative": ("gemini", "gemini-4-neon", "medium"),
                "writing": ("gemini", "gemini-4-neon", "medium"),
                "research": ("gemini", "gemini-4-argon", "xhigh"),
                "vision": ("gemini", "gemini-4-neon", "medium"),
                "critical-ops": ("gemini", "gemini-4-neon", "high"),
            },
        ),
    ],
    ids=["anthropic", "copilot", "gemini"],
)
def test_single_provider_tier_and_effort_invariants(
    matrix_name: str, expected_winners: dict[str, tuple[str, str, str | None]]
) -> None:
    """Single-provider matrices pick the intended model tier and effort/thinking level per role."""
    roles = _load_matrix(matrix_name).get("roles") or {}

    async def _check() -> None:
        coordinator, providers = _fake_host()
        for role_name, (
            expected_provider,
            expected_model,
            expected_effort,
        ) in expected_winners.items():
            resolved = await resolve_model_role(
                [role_name], roles, providers, coordinator=coordinator
            )
            actual = (
                resolved[0]["provider"],
                resolved[0]["model"],
                _effort_or_thinking(resolved[0]["config"]),
            )
            assert actual == (
                expected_provider,
                expected_model,
                expected_effort,
            ), f"{matrix_name}/{role_name}: got {resolved[0]!r}"

    asyncio.run(_check())
