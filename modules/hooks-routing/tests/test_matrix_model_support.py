"""Haiku glob resolution and general model-support routing invariants."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml

from amplifier_module_hooks_routing.knob_consistency import (
    CallerContext,
    EscalationState,
    Preset,
)
from amplifier_module_hooks_routing.matrix_loader import (
    compose_effective_matrix,
    validate_matrix_inert_config,
)
from amplifier_module_hooks_routing.resolver import NoScopedRouteError, resolve_model_role

ROOT = Path(__file__).resolve().parents[3]

HAIKU_45 = ("claude-haiku-4-5", "claude-haiku-4-5-20251001")
HAIKU_55 = "claude-haiku-5-5"
HAIKU_56 = "claude-haiku-5-6"
HAIKU_EFFORTS = ("low", "medium", "high", "xhigh", "max")

SHIPPED_NATIVE_HAIKU = (
    ("anthropic", "fast", 0),
    ("balanced", "fast", 1),
    ("economy", "general", 1),
    ("economy", "fast", 1),
    ("economy", "coding", 1),
    ("economy", "ui-coding", 1),
    ("economy", "vision", 4),
)


def matrix(model, config=None, provider="anthropic"):
    return {
        "roles": {
            role: {
                "description": role,
                "candidates": [
                    {"provider": provider, "model": model, "config": config or {}},
                ],
            }
            for role in ("general", "fast")
        }
    }


def host(module="provider-anthropic", instance="synthetic-native", config=None, models=None):
    specs = [{"module": module, "instance_id": instance, "config": config or {}}]
    coord = SimpleNamespace(config={"providers": specs}, get_capability=lambda _: None)
    mounted = {instance: SimpleNamespace(list_models=AsyncMock(return_value=models or [HAIKU_55]))}
    return coord, mounted


@pytest.mark.parametrize("model", (HAIKU_55, HAIKU_56, "claude-haiku-*"))
@pytest.mark.parametrize("effort", HAIKU_EFFORTS)
@pytest.mark.parametrize("key", ("reasoning_effort", "effort"))
def test_haiku_effort_knobs_preserved_by_loader(model, effort, key):
    """Per-model Haiku wire validation belongs in provider-anthropic, not the router."""
    policy = matrix(model, {key: effort, "temperature": 1.0})
    before = deepcopy(policy)
    assert validate_matrix_inert_config(policy) == []
    effective, _, errors = compose_effective_matrix(policy)
    assert effective == before and policy == before and errors == []


@pytest.mark.asyncio
@pytest.mark.parametrize("effort", HAIKU_EFFORTS)
async def test_future_haiku_5_6_resolves_cleanly_via_glob_with_effort(effort):
    """Regression: future claude-haiku-5-6 must resolve cleanly via claude-haiku-*."""
    policy = matrix("claude-haiku-*", {"reasoning_effort": effort})
    coord, mounted = host(models=[HAIKU_45[0], HAIKU_55, HAIKU_56])
    selected = await resolve_model_role(
        ["fast"],
        policy["roles"],
        mounted,
        coordinator=coord,
        provider_module_allowlist=("provider-anthropic",),
    )
    assert selected == [
        {
            "provider": "synthetic-native",
            "model": HAIKU_56,
            "config": {"reasoning_effort": effort},
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("model", (HAIKU_55, HAIKU_56))
@pytest.mark.parametrize("effort", [*HAIKU_EFFORTS, None])
@pytest.mark.parametrize("mode", ["effort", "strict", "tier-and-effort"])
async def test_caller_effort_and_exact_instance_survive_clamping(model, effort, mode):
    coord, mounted = host(models=[model])
    preset = Preset(
        inherit=mode,
        tier_ladder={
            "anthropic": [
                ["claude-haiku-*"],
                ["claude-sonnet-*"],
            ]
        },
    )
    caller = CallerContext("anthropic", model, effort, "synthetic-native")
    target = model if mode == "effort" else "claude-sonnet-5-6"
    records = []

    async def record(value):
        records.append(value)

    selected = await resolve_model_role(
        ["fast"],
        matrix(target)["roles"],
        mounted,
        coordinator=coord,
        caller_context=caller,
        preset=preset,
        escalations=EscalationState(1),
        on_clamp=record,
        provider_module_allowlist=("provider-anthropic",),
    )
    assert selected[0]["model"] == model
    assert selected[0]["provider"] == "synthetic-native"
    assert selected[0]["config"] == ({} if effort is None else {"reasoning_effort": effort})
    assert records[0].granted_model == model and records[0].granted_effort == effort
    assert records[0].honored


@pytest.mark.asyncio
async def test_scope_still_exhausts_on_mismatched_module_allowlist():
    coord, mounted = host()
    with pytest.raises(NoScopedRouteError):
        await resolve_model_role(
            ["fast"],
            matrix(HAIKU_55)["roles"],
            mounted,
            coordinator=coord,
            provider_module_allowlist=("provider-openai",),
        )


@pytest.mark.asyncio
async def test_effective_knobs_match_real_foundation_clone_and_explicit_clear():
    from amplifier_foundation.spawn_utils import ProviderPreference, apply_provider_preferences

    original = {"default_model": HAIKU_45[0], "priority": 5, "thinking_budget_tokens": 32000}
    overrides = {"thinking_budget_tokens": None, "reasoning_effort": "high"}
    coord, mounted = host(config=original)
    selected = await resolve_model_role(
        ["fast"],
        matrix(HAIKU_55, overrides)["roles"],
        mounted,
        coordinator=coord,
    )
    before = deepcopy(coord.config)
    child = apply_provider_preferences(coord.config, [ProviderPreference(**selected[0])])
    child_config = child["providers"][0]["config"]
    assert child_config == {**original, **overrides, "default_model": HAIKU_55, "priority": 0}
    assert coord.config == before


@pytest.mark.asyncio
async def test_off_ladder_caller_is_not_claimed_honored():
    coord, mounted = host()
    records = []

    async def record(value):
        records.append(value)

    preset = Preset(inherit="strict", tier_ladder={"anthropic": [["claude-haiku-*"]]})
    await resolve_model_role(
        ["fast"],
        matrix(HAIKU_55)["roles"],
        mounted,
        coordinator=coord,
        preset=preset,
        caller_context=CallerContext("anthropic", "claude-sonnet-5-6", "high"),
        on_clamp=record,
    )
    assert records[0].honored is False and records[0].granted_effort is None
    assert "no ceiling could be derived" in records[0].reason


@pytest.mark.parametrize("path", sorted((ROOT / "routing").glob("*.yaml")), ids=lambda p: p.name)
def test_shipped_haiku_candidates_are_backend_qualified(path):
    policy = yaml.safe_load(path.read_text())
    assert validate_matrix_inert_config(policy) == []
    for data in policy["roles"].values():
        for candidate in data["candidates"]:
            model = candidate["model"]
            if "haiku" not in model:
                continue
            config = candidate.get("config", {})
            if candidate["provider"] == "anthropic":
                assert model == "claude-haiku-*" and config == {"extended_thinking": True}
            else:
                assert model == "claude-haiku-5.5" and not config


def test_seven_shipped_native_haiku_paths_are_retained():
    actual = set()
    for path in (ROOT / "routing").glob("*.yaml"):
        policy = yaml.safe_load(path.read_text())
        for role, data in policy["roles"].items():
            for index, candidate in enumerate(data["candidates"]):
                if candidate["provider"] == "anthropic" and "haiku" in candidate["model"]:
                    actual.add((path.stem, role, index))
    assert actual == set(SHIPPED_NATIVE_HAIKU)


@pytest.mark.asyncio
@pytest.mark.parametrize("name,role,index", SHIPPED_NATIVE_HAIKU)
@pytest.mark.parametrize("models,expected", [
    ([HAIKU_45[0]], HAIKU_45[0]),
    ([HAIKU_45[1]], HAIKU_45[1]),
    (list(reversed(HAIKU_45)), HAIKU_45[0]),
    ([HAIKU_55], HAIKU_55),
    ([HAIKU_45[1], HAIKU_55, HAIKU_45[0]], HAIKU_55),
    ([HAIKU_45[0], HAIKU_55, HAIKU_56], HAIKU_56),
])
async def test_shipped_native_haiku_globs_resolve_with_version_neutral_thinking(
    name, role, index, models, expected,
):
    from amplifier_foundation.spawn_utils import ProviderPreference, apply_provider_preferences

    raw = yaml.safe_load((ROOT / "routing" / f"{name}.yaml").read_text())
    before = deepcopy(raw)
    policy, preset, errors = compose_effective_matrix(raw)
    candidate = policy["roles"][role]["candidates"][index]
    assert candidate == {
        "provider": "anthropic", "model": "claude-haiku-*",
        "config": {"extended_thinking": True},
    }
    assert preset is None and errors == []
    coord, mounted = host(models=models)
    original_mount = deepcopy(coord.config)
    selected = await resolve_model_role(
        [role], policy["roles"], mounted, coordinator=coord,
    )
    assert selected == [{
        "provider": "synthetic-native", "model": expected,
        "config": {"extended_thinking": True},
    }]
    mounted["synthetic-native"].list_models.assert_awaited_once()
    child = apply_provider_preferences(coord.config, [ProviderPreference(**selected[0])])
    child_config = child["providers"][0]["config"]
    assert child_config["default_model"] == expected
    assert child_config["extended_thinking"] is True
    assert not ({"thinking_budget_tokens", "thinking_budget", "budget_tokens",
                 "reasoning_effort", "effort"} & child_config.keys())
    assert coord.config == original_mount and raw == before


@pytest.mark.asyncio
@pytest.mark.parametrize("model,config", [
    *[(model, {"thinking_budget_tokens": 32000}) for model in HAIKU_45],
    *[(HAIKU_55, {"reasoning_effort": effort}) for effort in HAIKU_EFFORTS],
    (HAIKU_56, {"reasoning_effort": "high"}),
])
async def test_explicit_custom_pin_overrides_stock_glob_unchanged(model, config):
    stock = yaml.safe_load((ROOT / "routing" / "balanced.yaml").read_text())
    override = {"fast": {"candidates": [{"provider": "anthropic", "model": model, "config": config}]}}
    before = deepcopy(stock), deepcopy(override)
    policy, _, errors = compose_effective_matrix(stock, config_overrides=override)
    coord, mounted = host(models=[HAIKU_45[0], HAIKU_55, HAIKU_56])
    selected = await resolve_model_role(["fast"], policy["roles"], mounted, coordinator=coord)
    assert selected == [{"provider": "synthetic-native", "model": model, "config": config}]
    assert errors == [] and (stock, override) == before
    mounted["synthetic-native"].list_models.assert_not_called()


@pytest.mark.asyncio
async def test_rejected_candidate_does_not_contaminate_next_candidate_clamp():
    """A rejected candidate with cleared output_config must not break clamping on the winner."""
    coord, mounted = host(models=["claude-sonnet-5-6", HAIKU_56])
    roles = {
        "general": {
            "description": "general",
            "candidates": [
                {
                    "provider": "anthropic",
                    "model": "claude-sonnet-*",
                    "config": {"extra_request_params": {"output_config": {}}},
                },
                {
                    "provider": "anthropic",
                    "model": HAIKU_56,
                    "config": {"extra_request_params": {"output_config": {"effort": "high"}}},
                },
            ],
        }
    }
    preset = Preset(inherit="effort")
    caller = CallerContext("anthropic", "claude-opus-5-6", "low", "synthetic-native")
    records = []

    async def record(value):
        records.append(value)

    async def accept(candidate):
        return candidate["model"] == HAIKU_56

    selected = await resolve_model_role(
        ["general"],
        roles,
        mounted,
        coordinator=coord,
        caller_context=caller,
        preset=preset,
        on_clamp=record,
        candidate_accept=accept,
    )
    assert len(selected) == 1
    assert selected[0]["model"] == HAIKU_56
    assert selected[0]["config"]["reasoning_effort"] == "low"
    assert selected[0]["config"]["extra_request_params"]["output_config"]["effort"] == "low"
    assert len(records) == 1
    assert records[0].granted_model == HAIKU_56
    assert records[0].granted_effort == "low"
    assert records[0].honored is True


@pytest.mark.asyncio
@pytest.mark.parametrize("inherited", [False, True])
async def test_nested_output_config_effort_clamps_on_non_haiku_model(inherited):
    """Generalized nested output_config.effort clamping applies to non-Haiku models too."""
    knobs = {"extra_request_params": {"output_config": {"effort": "max"}}}
    coord, mounted = host(
        config=knobs if inherited else {},
        models=["claude-sonnet-5-6"],
    )
    roles = matrix("claude-sonnet-*", {} if inherited else knobs)["roles"]
    preset = Preset(inherit="effort")
    caller = CallerContext("anthropic", "claude-sonnet-5-6", "low", "synthetic-native")
    records = []

    async def record(value):
        records.append(value)

    selected = await resolve_model_role(
        ["general"],
        roles,
        mounted,
        coordinator=coord,
        caller_context=caller,
        preset=preset,
        on_clamp=record,
    )
    assert len(selected) == 1
    assert selected[0]["model"] == "claude-sonnet-5-6"
    assert selected[0]["config"]["reasoning_effort"] == "low"
    assert selected[0]["config"]["extra_request_params"]["output_config"]["effort"] == "low"
    assert len(records) == 1
    assert records[0].granted_model == "claude-sonnet-5-6"
    assert records[0].granted_effort == "low"
    assert records[0].honored is True
