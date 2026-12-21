"""October catalog refresh: test outcomes, not just model-pattern spelling."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "modules" / "hooks-routing"))

from amplifier_module_hooks_routing.knob_consistency import (  # noqa: E402
    CallerContext,
    parse_preset,
    rung_of,
)
from amplifier_module_hooks_routing.resolver import resolve_model_role  # noqa: E402
from amplifier_module_hooks_routing.resolver_class import MatrixModelRoleResolver  # noqa: E402


def matrix(name):
    return yaml.safe_load((ROOT / "routing" / f"{name}.yaml").read_text())


def provider(ids):
    return SimpleNamespace(list_models=AsyncMock(return_value=[SimpleNamespace(id=i) for i in ids]))


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["openai", "openai-chatgpt"])
@pytest.mark.parametrize("name", ["balanced", "economy", "openai"])
async def test_luna_selection_tracks_gpt6_without_selecting_fast(name, backend):
    data = matrix(name)
    mounted = {backend: provider(["gpt-5.6-luna", "gpt-6-luna", "gpt-6-luna-fast"])}
    checked = 0
    for role, definition in data["roles"].items():
        for candidate in definition["candidates"]:
            if candidate["provider"] == "openai" and candidate["model"].endswith("-luna"):
                result = await resolve_model_role(
                    [role], {role: {"candidates": [candidate]}}, mounted
                )
                assert result[0]["model"] == "gpt-6-luna"
                checked += 1
    assert checked > 0


@pytest.mark.parametrize("model,rung", [
    ("gpt-6-luna", 0), ("gpt-6-luna-fast", 0),
    ("gpt-6-sol", 2), ("gpt-6-astra", 2), ("gpt-6-astra-fast", 2),
    ("gpt-6.1-sol", 2), ("gpt-6.2-sol", 2),
    ("gpt-6.2-astra", 2), ("gpt-6.3-astra", 2), ("gpt-6.3-astra-fast", 2), ("gpt-5.6-terra", 1),
])
def test_current_gpt6_models_are_classified(model, rung):
    preset = parse_preset(matrix("openai"))
    assert rung_of(model, preset.tier_ladder["openai"]) == rung


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["openai", "openai-chatgpt"])
@pytest.mark.parametrize("model", ["gpt-5.6-luna", "gpt-6-luna", "gpt-6-luna-fast"])
async def test_default_derived_strict_context_keeps_exact_caller_model(backend, model):
    pytest.importorskip("amplifier_foundation.spawn_utils")
    data = matrix("openai")
    mounted = {backend: provider([
        "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.6-luna-fast", "gpt-6-luna", "gpt-6-luna-fast",
    ])}
    plan = {"providers": [{
        "module": f"provider-{backend}", "id": backend,
        "config": {"priority": 0, "default_model": model, "reasoning_effort": "medium"},
    }]}
    coordinator = SimpleNamespace(config=plan)
    resolver = MatrixModelRoleResolver(
        data["roles"], mounted, "openai", coordinator, preset=parse_preset(data)
    )
    prefs = await resolver.resolve("reasoning")  # No manufactured canonical caller.
    assert prefs[0].provider == backend
    assert prefs[0].model == model
    assert prefs[0].config["reasoning_effort"] == "medium"
    assert resolver.clamp_records[-1].honored


@pytest.mark.asyncio
async def test_explicit_context_does_not_substitute_fast_sibling():
    data = matrix("openai")
    result = await resolve_model_role(
        ["reasoning"], data["roles"],
        {"openai-chatgpt": provider(["gpt-5.6-luna", "gpt-5.6-luna-fast"])},
        caller_context=CallerContext("openai", "gpt-5.6-luna", "medium"),
        preset=parse_preset(data),
    )
    assert result[0]["model"] == "gpt-5.6-luna"


def test_copilot_pins_refresh_all_matrices():
    forbidden = {"claude-sonnet-5", "claude-opus-5", "gpt-5.6-luna", "gpt-5.6-sol", "gemini-3.5-flash"}
    for path in (ROOT / "routing").glob("*.yaml"):
        data = yaml.safe_load(path.read_text())
        for role in data["roles"].values():
            for candidate in role["candidates"]:
                if candidate["provider"] == "github-copilot":
                    assert candidate["model"] not in forbidden, path.name
    vision = matrix("copilot")["roles"]["vision"]["candidates"][0]
    assert vision["model"] == "claude-sonnet-5.5"


def test_interim_openai_candidates_are_v6_and_terra_is_no_longer_selected():
    checked = 0
    for path in (ROOT / "routing").glob("*.yaml"):
        for role in yaml.safe_load(path.read_text())["roles"].values():
            for candidate in role["candidates"]:
                assert "terra" not in candidate["model"]
                if candidate["provider"] == "openai":
                    assert candidate["model"] in {
                        "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra", "gpt-[6-9]*-luna", "gpt-6-luna",
                    }
                    checked += 1
                if candidate["provider"] == "github-copilot" and candidate["model"].startswith("gpt-"):
                    assert candidate["model"] in {"gpt-6.2-sol", "gpt-6-luna"}
    # Original candidates plus API image controllers in three shared strategies.
    assert checked == 49 + 26 + 3


@pytest.mark.asyncio
async def test_current_luna_selector_does_not_demote_to_pre6_catalog():
    data = matrix("openai")
    result = await resolve_model_role(
        ["fast"], data["roles"], {"openai": provider(["gpt-5.6-luna", "gpt-5.6-luna-fast"])}
    )
    assert result == []


@pytest.mark.asyncio
async def test_exact_chatgpt_fallback_preserves_origin_with_both_backends():
    data = matrix("openai")
    result = await resolve_model_role(
        ["reasoning"], data["roles"],
        {"openai": provider(["gpt-6-luna"]), "subscription": provider(["gpt-6-luna-fast"])},
        caller_context=CallerContext("openai", "gpt-6-luna-fast", "medium", "subscription"),
        preset=parse_preset(data),
    )
    assert result[0]["provider"] == "subscription"
    assert result[0]["model"] == "gpt-6-luna-fast"


def test_explicit_backend_ladder_is_not_normalized():
    from amplifier_module_hooks_routing.knob_consistency import derive_caller_context
    data = matrix("openai")
    data["preset"]["tier_ladder"]["openai-chatgpt"] = [["gpt-6-luna*"]]
    coordinator = SimpleNamespace(config={"providers": [{
        "module": "provider-openai-chatgpt", "id": "subscription",
        "config": {"default_model": "gpt-6-luna"},
    }]})
    caller = derive_caller_context(coordinator, parse_preset(data))
    assert caller.family == "openai-chatgpt" and caller.provider_key == "subscription"


@pytest.mark.asyncio
async def test_derived_exact_fallback_prefers_instance_id_over_conflicting_id():
    pytest.importorskip("amplifier_foundation.spawn_utils")
    data = matrix("openai")
    mounted = {"openai": provider(["gpt-6-luna"]),
               "subscription": provider(["gpt-6-luna-fast"])}
    coordinator = SimpleNamespace(config={"providers": [
        {"module": "provider-openai", "id": "openai",
         "config": {"priority": 1, "default_model": "gpt-5.6-terra"}},
        {"module": "provider-openai-chatgpt", "instance_id": "subscription", "id": "openai",
         "config": {"priority": 0, "default_model": "gpt-6-luna-fast", "reasoning_effort": "medium"}},
    ]})
    resolver = MatrixModelRoleResolver(data["roles"], mounted, "openai", coordinator,
                                      preset=parse_preset(data))
    preferences = await resolver.resolve("reasoning")
    assert preferences[0].provider == "subscription"
    assert preferences[0].model == "gpt-6-luna-fast"
    from amplifier_foundation.spawn_utils import apply_provider_preferences_with_resolution
    coordinator.get = lambda key: mounted if key == "providers" else None
    child = await apply_provider_preferences_with_resolution(coordinator.config, preferences, coordinator)
    assert child["providers"][1]["config"]["default_model"] == "gpt-6-luna-fast"
    assert child["providers"][1]["config"]["priority"] == 0
    assert child["providers"][0]["config"]["priority"] > 0


@pytest.mark.asyncio
async def test_december_2026_refresh_resolves_claude_56_astra_63_and_gemini_4():
    mounted = {
        "anthropic": provider(["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]),
        "openai": provider(["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna"]),
        "gemini": provider([
            "gemini-4-neon", "gemini-4-argon", "gemini-4-hydrogen",
            "gemini-4-neon-preview", "gemini-omni-neon",
            "gemini-3.8-flash", "gemini-3.1-pro-preview",
        ]),
    }
    coordinator = SimpleNamespace(config={"providers": [
        {"module": f"provider-{name}", "instance_id": name, "config": {}}
        for name in mounted
    ]})

    quality_roles = matrix("quality")["roles"]
    quality_expected = {
        "general": ("gemini", "gemini-4-neon"),
        "fast": ("openai", "gpt-6.2-sol"),
        "coding": ("anthropic", "claude-opus-5-6"),
        "ui-coding": ("anthropic", "claude-opus-5-6"),
        "security-audit": ("anthropic", "claude-opus-5-6"),
        "reasoning": ("anthropic", "claude-opus-5-6"),
        "critique": ("anthropic", "claude-opus-5-6"),
        "creative": ("anthropic", "claude-opus-5-6"),
        "writing": ("anthropic", "claude-opus-5-6"),
        "research": ("anthropic", "claude-opus-5-6"),
        "vision": ("gemini", "gemini-4-neon"),
        "image-gen": ("openai", "gpt-6.2-astra"),
        "critical-ops": ("anthropic", "claude-opus-5-6"),
    }
    for role, expected in quality_expected.items():
        res = await resolve_model_role([role], quality_roles, mounted, coordinator=coordinator)
        assert (res[0]["provider"], res[0]["model"]) == expected, f"quality/{role}"

    balanced_roles = matrix("balanced")["roles"]
    balanced_expected = {
        "general": ("gemini", "gemini-4-neon"),
        "fast": ("openai", "gpt-6-luna"),
        "coding": ("anthropic", "claude-sonnet-5-6"),
        "ui-coding": ("anthropic", "claude-sonnet-5-6"),
        "security-audit": ("anthropic", "claude-opus-5-6"),
        "reasoning": ("anthropic", "claude-opus-5-6"),
        "critique": ("anthropic", "claude-opus-5-6"),
        "creative": ("anthropic", "claude-opus-5-6"),
        "writing": ("anthropic", "claude-opus-5-6"),
        "research": ("anthropic", "claude-opus-5-6"),
        "vision": ("gemini", "gemini-4-neon"),
        "image-gen": ("openai", "gpt-6.2-sol"),
        "critical-ops": ("anthropic", "claude-opus-5-6"),
    }
    for role, expected in balanced_expected.items():
        res = await resolve_model_role([role], balanced_roles, mounted, coordinator=coordinator)
        assert (res[0]["provider"], res[0]["model"]) == expected, f"balanced/{role}"


@pytest.mark.asyncio
async def test_gemini_4_globs_fall_back_to_gemini_3_when_absent():
    roles = matrix("gemini")["roles"]
    gemini_4_only = {"gemini": provider(["gemini-4-neon", "gemini-4-argon", "gemini-4-hydrogen"])}
    gemini_3_only = {"gemini": provider(["gemini-3.8-flash", "gemini-3.1-pro-preview"])}

    assert (await resolve_model_role(["general"], roles, gemini_4_only))[0]["model"] == "gemini-4-neon"
    assert (await resolve_model_role(["reasoning"], roles, gemini_4_only))[0]["model"] == "gemini-4-argon"
    assert (await resolve_model_role(["fast"], roles, gemini_4_only))[0]["model"] == "gemini-4-hydrogen"

    assert (await resolve_model_role(["general"], roles, gemini_3_only))[0]["model"] == "gemini-3.1-pro-preview"
    assert (await resolve_model_role(["reasoning"], roles, gemini_3_only))[0]["model"] == "gemini-3.1-pro-preview"
    assert (await resolve_model_role(["fast"], roles, gemini_3_only))[0]["model"] == "gemini-3.8-flash"


def test_quality_openai_efforts_never_invert_below_balanced():
    order = {"none": 0, "minimal": 1, "low": 2, "medium": 3, "high": 4, "xhigh": 5, "max": 6}
    quality_roles = matrix("quality")["roles"]
    balanced_roles = matrix("balanced")["roles"]
    for role in quality_roles:
        if role == "image-gen":
            continue
        q_openai = next(c for c in quality_roles[role]["candidates"] if c["provider"] == "openai")
        b_openai = next(c for c in balanced_roles[role]["candidates"] if c["provider"] == "openai")
        q_eff = q_openai["config"]["reasoning_effort"]
        b_eff = b_openai["config"]["reasoning_effort"]
        assert order[q_eff] >= order[b_eff], f"{role}: quality {q_eff} < balanced {b_eff}"


def test_quality_anthropic_and_gemini_efforts_never_invert_below_balanced():
    order = {None: 0, "none": 0, "minimal": 1, "low": 2, "medium": 3, "high": 4, "xhigh": 5, "max": 6}
    quality_roles = matrix("quality")["roles"]
    balanced_roles = matrix("balanced")["roles"]
    for role in quality_roles:
        if role == "image-gen":
            continue
        q_anth = next(c for c in quality_roles[role]["candidates"] if c["provider"] == "anthropic")
        b_anth = next(c for c in balanced_roles[role]["candidates"] if c["provider"] == "anthropic")
        q_anth_eff = (q_anth.get("config") or {}).get("reasoning_effort")
        b_anth_eff = (b_anth.get("config") or {}).get("reasoning_effort")
        assert order[q_anth_eff] >= order[b_anth_eff], (
            f"anthropic/{role}: quality {q_anth_eff} < balanced {b_anth_eff}"
        )

        q_gem = next(c for c in quality_roles[role]["candidates"] if c["provider"] == "gemini")
        b_gem = next(c for c in balanced_roles[role]["candidates"] if c["provider"] == "gemini")
        q_gem_eff = (
            (q_gem.get("config") or {})
            .get("extra_request_params", {})
            .get("thinking_config", {})
            .get("thinking_level")
        )
        b_gem_eff = (
            (b_gem.get("config") or {})
            .get("extra_request_params", {})
            .get("thinking_config", {})
            .get("thinking_level")
        )
        assert q_gem_eff is not None and b_gem_eff is not None, (
            f"gemini/{role}: missing thinking_level ({q_gem_eff!r} vs {b_gem_eff!r})"
        )
        assert order[q_gem_eff] >= order[b_gem_eff], (
            f"gemini/{role}: quality {q_gem_eff} < balanced {b_gem_eff}"
        )


def test_copilot_claude_pins_held_at_55():
    for path in (ROOT / "routing").glob("*.yaml"):
        data = yaml.safe_load(path.read_text())
        for role, definition in data["roles"].items():
            for candidate in definition["candidates"]:
                if candidate["provider"] == "github-copilot" and candidate["model"].startswith("claude-"):
                    assert candidate["model"] in {
                        "claude-opus-5.5", "claude-sonnet-5.5", "claude-haiku-5.5",
                    }, f"{path.name}/{role}: unexpected copilot pin {candidate['model']}"


@pytest.mark.parametrize("name", ["balanced", "quality"])
def test_every_opus_role_retains_lower_priority_sonnet_fallback(name):
    roles = matrix(name)["roles"]
    for role, definition in roles.items():
        candidates = definition["candidates"]
        opus_indices = [
            idx for idx, c in enumerate(candidates)
            if c["provider"] == "anthropic" and c["model"] == "claude-opus-*"
        ]
        if not opus_indices:
            continue
        sonnet_indices = [
            idx for idx, c in enumerate(candidates)
            if c["provider"] == "anthropic" and c["model"] == "claude-sonnet-*"
        ]
        assert sonnet_indices and sonnet_indices[-1] > opus_indices[0], (
            f"{name}/{role}: anthropic/claude-opus-* must retain a lower-priority "
            "anthropic/claude-sonnet-* fallback for Sonnet-only inventories"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,opus_roles,fast_expected",
    [
        (
            "balanced",
            {"security-audit", "reasoning", "critique", "creative", "writing", "research", "critical-ops"},
            "claude-haiku-5-5",
        ),
        (
            "quality",
            {
                "general", "coding", "ui-coding", "security-audit", "reasoning",
                "critique", "creative", "writing", "research", "vision", "critical-ops",
            },
            "claude-sonnet-5-6",
        ),
    ],
)
async def test_anthropic_opus_wins_with_full_inventory_and_sonnet_fallback_covers_sonnet_only(
    name, opus_roles, fast_expected,
):
    roles = matrix(name)["roles"]
    coordinator = SimpleNamespace(config={"providers": [
        {"module": "provider-anthropic", "instance_id": "anthropic", "config": {}}
    ]})
    full = {"anthropic": provider(["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"])}
    sonnet_only = {"anthropic": provider(["claude-sonnet-5-6", "claude-haiku-5-5"])}

    for role in roles:
        if role == "image-gen":
            continue
        full_res = await resolve_model_role([role], roles, full, coordinator=coordinator)
        expected_full = fast_expected if role == "fast" else (
            "claude-opus-5-6" if role in opus_roles else "claude-sonnet-5-6"
        )
        assert full_res and full_res[0]["model"] == expected_full, f"{name}/{role} full"

        sonnet_res = await resolve_model_role([role], roles, sonnet_only, coordinator=coordinator)
        expected_sonnet = fast_expected if role == "fast" else "claude-sonnet-5-6"
        assert sonnet_res and sonnet_res[0]["model"] == expected_sonnet, f"{name}/{role} sonnet-only"