# Matrix Curator Guide

How to update existing routing matrices or create new ones.

---

## YAML Schema

Every matrix file has three top-level fields and a `roles` map:

```yaml
name: my-matrix
description: "Short description of the matrix's philosophy."
updated: "2026-02-28"

roles:
  general:
    description: "Balanced catch-all for unspecialized tasks"
    candidates:
      - provider: anthropic
        model: claude-sonnet-4-6
      - provider: openai
        model: "gpt-[0-9].[0-9]"

  fast:
    description: "Quick parsing, classification, utility work"
    candidates:
      - provider: anthropic
        model: claude-haiku-4-5
```

### Top-Level Fields

| Field | Required | Description |
|-------|----------|-------------|
| `name` | Yes | Matrix identifier (matches the filename without `.yaml`) |
| `description` | Yes | One-line description of this matrix's design philosophy |
| `updated` | Yes | Last update date in `YYYY-MM-DD` format |
| `roles` | Yes | Map of role names to role definitions |

### Role Definition

| Field | Required | Description |
|-------|----------|-------------|
| `description` | Yes | What this role is for — shown in `amplifier routing show` |
| `candidates` | Yes | Ordered list of provider/model candidates (tried top-to-bottom) |

### Candidate Fields

| Field | Required | Description |
|-------|----------|-------------|
| `provider` | Yes | Module type name (e.g., `anthropic`, `openai`, `gemini`) — or a multi-instance id (see [Multi-Instance Providers](#multi-instance-providers)) |
| `model` | Yes | Exact model name or glob pattern |
| `config` | No | Optional map of parameters passed to the provider session config |

---

## Provider Names

The `provider` field uses the module **type name**, not the full module identifier.
Match the name the provider module registers under via `coordinator.mount(...)`
— not the `pyproject.toml` entry-point key.

| Write this | Not this |
|------------|----------|
| `anthropic` | `provider-anthropic` |
| `openai` | `provider-openai` |
| `gemini` | `provider-gemini`, `google` |
| `ollama` | `provider-ollama` |
| `github-copilot` | `provider-github-copilot` |

> **Note (2026-04-22):** Earlier versions of this guide showed `google` for the
> Gemini provider. That was wrong — the module mounts under `gemini`, and
> `provider: google` silently failed resolution in every matrix. Fixed in all
> shipped matrices; update any user-written matrices or `settings.yaml`
> overrides that still use `google`.

---

## Multi-Instance Providers

Users can run multiple instances of the same provider module — for example,
two `provider-openai` instances pointing at different endpoints (one real
OpenAI, one internal vLLM server). Configure them via `settings.yaml` with
unique `id:` values:

```yaml
# ~/.amplifier/settings.yaml
config:
  providers:
    - module: provider-openai
      id: openai-internal
      config:
        base_url: https://internal-llm.company.com/v1
        api_key: sk-internal-inline
        default_model: codellama-70b

    - module: provider-openai
      id: openai-main
      config:
        base_url: https://api.openai.com/v1
        api_key: ${OPENAI_API_KEY}
        default_model: gpt-5.5
```

In a matrix, **reference a specific instance by its id** as the `provider:`
value:

```yaml
roles:
  coding:
    candidates:
      - provider: openai-internal     # matches coordinator key "openai-internal"
        model: codellama-70b
  reasoning:
    candidates:
      - provider: openai-main         # matches coordinator key "openai-main"
        model: "gpt-[0-9].[0-9]"
        config:
          reasoning_effort: xhigh
```

How it works: the `id:` in settings.yaml is mapped to the kernel's
`instance_id` during mount plan assembly, and the provider is re-mounted under
that key in `coordinator.providers`. The resolver's `find_provider_by_type`
does an exact-key match first, so any arbitrary instance id works in the
`provider:` field.

### Bare types against a multi-instance setup

When a candidate names a **bare module type** (`provider: anthropic`) and no
provider is keyed by that bare type — the normal shape once every instance has
an explicit `id:` — `find_provider_by_type` must choose between several
instances of the same module. It resolves in this order:

1. **Model intent.** An instance whose own `default_model` satisfies the
   candidate's `model:` pattern wins. An instance configured for a model was
   configured *with the knobs for that model*.
2. **Priority.** Among instances that match (or when none declares a matching
   `default_model`), the lowest `priority` number wins.

This ordering matters because `spawn_utils._apply_single_override` clones the
**entire config** of the selected instance and overrides only `default_model`.
Selecting by priority alone therefore mounts the requested model while
carrying another tier's knobs. Concretely, given

```yaml
- id: opus     # priority 1,  reasoning_effort: xhigh, fallback_on_overload: true
- id: haiku    # priority 12, reasoning_effort: high
```

a `fast` role asking for `provider: anthropic, model: claude-haiku-*` used to
resolve to **opus**, mounting haiku with `xhigh` and `fallback_on_overload` —
neither of which haiku honours — and emitting two `[PROVIDER]` warnings, while
the purpose-built haiku instance went unused. Step 1 picks `haiku`.

The selection is logged at INFO whenever model intent overrides the
priority-only pick, so the decision is visible without reading the YAML.

If you want to bypass the heuristic entirely, name the instance directly
(`provider: haiku`) — the exact-key match runs first and always wins.

**API key caveat:** The CLI `amplifier provider add` wizard currently stores
both instances' api_key values in the same env var (e.g. `$OPENAI_API_KEY`),
so two instances via the wizard collide in the keyring. Until that's fixed,
authors of multi-instance configs should edit `settings.yaml` directly and
inline the keys (or use distinct env var names per instance).

---

## Model Names: Exact vs Globs

**Exact names** pin a specific model version:

```yaml
- provider: anthropic
  model: claude-sonnet-4-6
```

Use exact names when you want precision — the matrix won't silently shift to a newer model.

**Glob patterns** match dynamically against available models:

```yaml
- provider: ollama
  model: "*"              # any model from this provider

- provider: anthropic
  model: claude-sonnet-*  # latest Sonnet variant
```

Use globs when you want the candidate to auto-match the latest available model. The `"*"` pattern is useful for providers like Ollama where the user chooses which models to install.

---

## Required Roles

Every matrix **must** define these two roles:

- **`general`** — the catch-all fallback for agents that don't specify a model role
- **`fast`** — used by utility agents and quick classification tasks

The remaining 11 roles are optional: `coding`, `ui-coding`, `security-audit`, `reasoning`, `critique`, `creative`, `writing`, `research`, `vision`, `image-gen`, and `critical-ops`. If an agent requests a role that isn't defined, it falls back through its `model_role` list until it finds a defined role.

---

## The `config` Key

The optional `config` map is passed directly to the provider's session configuration. Use it for model-specific parameters:

```yaml
- provider: anthropic
  model: claude-opus-4-6
  config:
    reasoning_effort: high

- provider: openai
  model: "gpt-[0-9].[0-9]"
  config:
    reasoning_effort: high
```

Common values:

| Key | Values | Effect |
|-----|--------|--------|
| `reasoning_effort` | `none`, `low`, `medium`, `high`, `xhigh` | Controls extended thinking / chain-of-thought depth |

Only include `config` when a candidate genuinely needs different parameters from the provider default. Most candidates don't need it.

> **A key only works if the target actually reads it.** Validation of the
> `config` map is closed on VALUES but open on KEYS — a key the provider does
> not declare passes silently and is then read by nobody. The loader now
> rejects known-inert combinations up front (`INERT_CONFIG_RULES` in
> `modules/hooks-routing/amplifier_module_hooks_routing/matrix_loader.py`),
> logging an ERROR and removing Gemini's inert key from the effective matrix.
> Haiku's distinct concrete compatibility guard raises instead of removing intent.
>
> **Two checks are enforced today, and they key differently:**
>
> | rule | keys on | why |
> |---|---|---|
> | `reasoning_effort` / `effort` on any **`gemini`** candidate | the PROVIDER | provider-gemini never reads an effort key from mount config, so *every* model it serves is affected |
> | Haiku effort/manual thinking compatibility | exact MODEL and mounted BACKEND | Native 5.5 accepts effort/adaptive thinking; native 4.5 uses manual budgets. Globs defer to the actual resolved model. |
>
> **Gemini.** provider-gemini consumes a closed set of 15 mount-config keys
> and no effort key is among them, so the setting is inert at *every* value.
> To control Gemini's thinking depth from a matrix, use the one mount-config
> key gemini does merge into the request:
>
> ```yaml
> - provider: gemini
>   model: gemini-3.7-flash        # pin an exact 3.x id — see caution below
>   config:
>     extra_request_params:
>       thinking_config:
>         thinking_level: high     # minimal | low | medium | high
> ```
>
> **`openai-chatgpt` used to have this defect too** (found 2026-09-07 the same
> way) and was fixed at the source the same day: the provider now bridges
> `reasoning_effort` from mount config to the request exactly as `provider-openai`
> does (amplifier-module-provider-openai-chatgpt PR #10). No matrix-side
> workaround remains, and none should be reintroduced -- if a provider is found
> to drop a key, fix the provider, and only carry an `INERT_CONFIG_RULES` row
> while the provider fix is unmerged.
>
> Caution: gemini-2.x models reject `thinking_level` with a 400 and accept
> only the legacy `thinking_budget`, so a class glob that can resolve to a 2.x
> id must be pinned first. The shipped matrices solve this with a DIGIT-ANCHORED
> glob instead of a pin -- `gemini-[3-9]*-pro-preview`, `gemini-[3-9]*-flash` --
> which stays adaptive while structurally excluding every 2.x id.
>
> Ceiling: Gemini has **no `xhigh` and no `max`**. The levels are
> `minimal | low | medium | high`, and `minimal` is not universal --
> gemini-3.8-flash errors on it. The shipped matrices use only low/medium/high.
>
> **Legacy Haiku 4.5 only.** The previous wire observation (1,438 requests,
> effort absent, budget 32000) does not establish 5.5 semantics. On qualified
> native 4.5 use the manual-budget knob (`low` previously mapped to 4096,
> higher effort labels to 32000), not a native effort claim:
>
> ```yaml
> - provider: anthropic
>   model: claude-haiku-4-5
>   config:
>     thinking_budget_tokens: 32000
> ```

> **Key spelling and valid values are enforced by tests.** `reasoning_effort`
> is the single canonical spelling — legacy spellings like `effort` are inert
> on some providers and must not appear in matrix files. Valid values differ
> per provider — and, within a provider, per model. Do not rely on prose
> here: the authoritative allow-lists live in
> [`tests/matrix_validation_rules.yaml`](../tests/matrix_validation_rules.yaml),
> each annotated with the provider constant it was read from. Read them
> there, and extend them there when providers add keys or values.

> **A legal value is not the same as an honoured one.** Provider-wide choice
> metadata cannot qualify a concrete model/backend. Haiku compatibility now
> refuses incompatible explicit settings instead of erasing them; Gemini's
> provider-wide inert-key stripping remains separate.

### Haiku version and backend compatibility

`haiku_compatibility.py` is the shared loader/clamp/resolver/catalog truth:

| Concrete target | Effort | Manual thinking |
| --- | --- | --- |
| native Anthropic `claude-haiku-5-5` | `low`, `medium`, `high`, `xhigh`, `max` through provider `output_config` | budget knobs and `between_tools` refused; adaptive on by default |
| native Anthropic `claude-haiku-4-5` / `claude-haiku-4-5-20251001` | refused; no native effort | legacy budget permitted |
| unknown/future IDs, aliases, or unqualified backends | explicit effort refused with `haiku_compatibility_unknown` | explicit manual knobs refused with the same unknown code |

An unset effort stays unset in the plan; native 5.5's medium default belongs to
the updated provider, not routing. Literal `default`, `none` and `minimal` are
not aliases for unset. Copilot model spelling does not establish Anthropic native
protocol. These guards do not attest the installed provider's request encoder;
provider/full-stack qualification is separate.

The guard checks scalar thinking modes and the expert
`extra_request_params.thinking` / `extra_request_params.output_config.effort`
encoders as well as scalar effort/budget knobs. Explicit thinking disable with
`xhigh`/`max` is refused on native 5.5. A present `extended_thinking: null`
disables computed thinking just like `false`; omission retains adaptive thinking
and all five efforts. Qualified expert `thinking.type: adaptive` overrides that
lower-precedence disable; expert `disabled` retains the restriction. Other `None`
clears remain distinct from literal `default`/`none`. Caller inheritance also
clones an effective expert effort override after concrete selection; it does not
deep-merge a branch the preference
replaced. An explicit expert output-config clear is reported as unhonored effort,
not a false applied-effort claim.

Nested thinking `mode` is not a synonym for the provider-wire `type`
discriminator. A non-`None` nested mode, unknown discriminator, malformed leaf
or conflicting scalar/type representation raises
`haiku_thinking_representation_unknown`, with or without effort or matching
choice metadata. Expert thinking must be a type-bearing object or an explicit
clear, not a scalar mode. Empty objects remain unqualified in choice evidence.
This is conservative routing refusal, not a new provider encoding claim.
The snapshot allowlist has closed scalar leaf shapes and retains `None` clears;
see [catalog-api](catalog-api.md#exact-input-shapes). Literal dotted config keys
never borrow structurally qualified choice metadata, even at equal values.

Globs and arbitrary instance IDs defer loader checks until resolution supplies
the concrete model and exact mounted-module provenance. The resolver checks the
selected mount config after applying the same shallow preference overrides as
Foundation. A stale inherited 32000 budget therefore cannot reach native 5.5.
Even a policy handle named `gemini` can identify a native Anthropic mount:
loader model checks are not backend proof. Deferred generic globs finish
applicable Gemini inert-key stripping after actual module/model resolution.
`HaikuCompatibilityError` carries a stable `code`, `model`, and `key`; it does not
permit candidate/role fallback. Remove an incompatible custom setting explicitly
or pin a qualified target; nothing silently clears expert/caller intent.

#### October 9 native wildcard upgrade (supersedes October 7 pins)

With a synthetic catalog containing native 4.5, its dated snapshot and 5.5:

| Matrix / roles | Before | After |
| --- | --- | --- |
| `anthropic` / fast | exact `claude-haiku-4-5`, budget 32000 | `claude-haiku-*` → 5.5, `extended_thinking: true` |
| `balanced` / fast, native fallback | exact native 4.5, budget 32000 | same glob/config → 5.5 |
| `economy` / general, fast, coding, ui-coding, vision, native candidates | exact native 4.5, budget 32000 | same glob/config → 5.5 |
| `balanced` / fast; `economy` / fast, vision, Copilot candidates | exact `claude-haiku-4.5`, no manual-budget override | same pin/config; since 2026-12-03 exact `claude-haiku-5.5` |
| `economy` / general, coding, ui-coding, Copilot candidates | exact `claude-haiku-4.5`, no manual-budget override | exact `gpt-6-luna` since 2026-12-05 |
| `copilot` / fast | exact `claude-haiku-4.5`, no budget | same pin/config; since 2026-12-03 exact `claude-haiku-5.5` |

This restores automatic family selection for seven native candidates, with no
fixed budget or effort. On 4.5-only inventories the glob selects native 4.5,
including `claude-haiku-4-5-20251001` when only the dated ID is listed. The updated
provider uses manual thinking with default budget 32000 for 4.5 and adaptive
thinking for 5.5; unset 5.5 effort retains the vendor medium default.

This is **not unchanged resolution**: mixed inventories now select 5.5. The
fixed-roster golden fixture changes only six selected native Haiku configs to
`extended_thinking: true`; economy vision still selects its unchanged Copilot
predecessor in that roster. Role order and unrelated efforts remain unchanged.
Explicit 4.5 pins/manual budgets and exact 5.5 candidates with valid effort remain
intact. An inherited/custom manual budget on selected 5.5 still raises
`HaikuCompatibilityError` before candidate/role fallback; routing does not erase
the budget or downgrade to 4.5.

Users adopt this through updated routing and provider versions when the shipped
matrix wins loading. A shadowing custom matrix keeps its policy; saved pins and
preferences are not rewritten. The wildcard does not qualify hypothetical future
versions. Automatic selection is not a comparative quality/cost win, native
computer-use acceptance, entitlement proof or evidence of deployed adoption.

---

## Adding a New Role

1. Add the role definition under `roles` in each matrix file that should support it:

```yaml
roles:
  # ... existing roles ...

  my-new-role:
    description: "What this role is for"
    candidates:
      - provider: anthropic
        model: claude-sonnet-4-6
      - provider: openai
        model: "gpt-[0-9].[0-9]"
```

2. Update the context file (`context/routing-instructions.md`) to mention the new role so agents know it exists.

3. New roles don't need to be added to every matrix — agents using fallback chains will gracefully skip missing roles.

---

## Adding a New Matrix File

1. Create a new YAML file in the `routing/` directory (e.g., `routing/local-only.yaml`).

2. Define at least `general` and `fast` roles.

3. Set `name` to match the filename (without `.yaml`).

4. The matrix becomes available immediately via `amplifier routing list` and `amplifier routing use <name>`.

---

## Testing Your Matrix

Use the CLI to verify your matrix resolves correctly against installed providers:

```bash
# Show resolved roles for the active matrix
amplifier routing show

# Show a specific matrix
amplifier routing show quality

# List all available matrices
amplifier routing list
```

`amplifier routing show` displays each role, its resolved provider/model (based on what you have installed), and whether any roles failed to resolve.

---

## The `base` Keyword (User Overrides)

Users can override specific roles in their `settings.yaml` without editing matrix files. This is for **user configuration**, not for matrix files themselves.

```yaml
# In ~/.amplifier/settings.yaml
routing:
  matrix: balanced
  overrides:
    coding:
      - provider: ollama
        model: codellama:70b
      - base  # append the matrix's original candidates after this
```

The `base` keyword tells the routing hook to insert the matrix's candidates for that role at that position. Without `base`, the override completely replaces the matrix's candidates.

**Do not use `base` in matrix files** — it only has meaning in user override configuration.

---

## Complete Role Taxonomy (13 Roles)

The routing system defines 13 roles organized into 5 categories. For full descriptions, fallback chain examples, and decision flowcharts, see `context/role-definitions.md`.

| # | Role | Category | Model Tier | Reasoning | Description |
|---|------|----------|------------|-----------|-------------|
| 1 | `general` | Foundation | Mid (Sonnet, GPT base) | default | Versatile catch-all, no specialization needed |
| 2 | `fast` | Foundation | Cheap (Haiku, GPT luna) | default | Quick utility tasks — parsing, classification, file ops |
| 3 | `coding` | Coding | Mid, code-specialized | default | Code generation, implementation, debugging |
| 4 | `ui-coding` | Coding | Mid, code-specialized | default | Frontend/UI code — components, layouts, styling |
| 5 | `security-audit` | Coding | Mid, code-specialized | xhigh | Vulnerability assessment, attack surface analysis |
| 6 | `reasoning` | Cognitive | Heavy (Opus, GPT sol) | xhigh | Deep architectural reasoning, system design |
| 7 | `critique` | Cognitive | Mid | extra-high | Analytical evaluation — finding flaws in existing work |
| 8 | `creative` | Cognitive | Heavy (Opus, GPT sol) | default | Design direction, aesthetic judgment |
| 9 | `writing` | Cognitive | Heavy (Opus, GPT sol) | default | Long-form content — docs, marketing, case studies |
| 10 | `research` | Cognitive | Heavy (Opus, GPT sol) | high | Deep investigation, information synthesis |
| 11 | `vision` | Capability | Mid, multimodal | default | Understanding visual input — screenshots, diagrams |
| 12 | `image-gen` | Capability | Specialized | default | Image generation, visual mockup creation |
| 13 | `critical-ops` | Operational | Heavy (Opus, GPT sol) | high | High-reliability operational tasks — infrastructure, orchestration |

---

## Sourcing Methodology

Model selection is informed by three complementary data sources, combined with human curation.

### Artificial Analysis Benchmarks

[Artificial Analysis](https://artificialanalysis.ai/) provides standardized benchmarks across providers. Use their leaderboard to compare:

- **Quality scores** (MMLU, HumanEval, GPQA) for capability assessment
- **Speed** (tokens/second) for latency-sensitive roles like `fast`
- **Cost** (per million tokens) for budget-conscious matrix variants
- **Context window** sizes for roles like `research` that benefit from long context

### StrongDM Weather Report Alignment

The StrongDM Weather Report categorizes AI model capabilities into 14 areas. The following table maps those categories to our 13 roles:

| Weather Report Category | Our Role | Notes |
|------------------------|----------|-------|
| General Knowledge | `general` | Broad factual and reasoning tasks |
| Coding | `coding` | Code generation and debugging |
| Frontend Development | `ui-coding` | Components, layouts, CSS |
| Security Analysis | `security-audit` | Vulnerability scanning, code auditing |
| System Design | `reasoning` | Architecture, multi-step planning |
| Code Review | `critique` | Evaluating existing work for flaws |
| Creative Writing | `creative` | Aesthetic direction, brand voice |
| Technical Writing | `writing` | Documentation, long-form content |
| Research & Analysis | `research` | Investigation and synthesis |
| Image Understanding | `vision` | Screenshot and diagram analysis |
| Image Generation | `image-gen` | Visual content creation |
| DevOps & Infrastructure | `critical-ops` | Deployment, orchestration |
| Quick Tasks & Classification | `fast` | Parsing, triage, bulk processing |
| Mathematical Reasoning | `reasoning` | Maps to reasoning for deep analysis |

### Curated Selection

After reviewing benchmark data and weather report alignment, follow this 3-step process:

1. **Shortlist candidates** — For each role, identify the top 2-3 models per provider based on benchmark rankings for that role's task type.
2. **Hands-on evaluation** — Test shortlisted models against representative prompts from real agent workflows. Benchmarks measure general capability; curation tests task-specific fit.
3. **Rank and commit** — Order candidates by preference (best first) in the matrix YAML. The routing hook tries candidates top-to-bottom.

---

## Curation Principles

### Pin Model Names

Use exact versioned names for deliberate pins, or bounded class-scoped globs
when live discovery is supported. Never use a broad glob as a tier policy.
The October 2026 interim update pins Sol 6.1, replacing Terra selections while
retaining role efforts. This approved opportunistic choice is not a quality eval.

**Good ✅ — class-scoped globs** for providers whose `list_models()` is backed
by a live API. These auto-track new releases within a class without silently
jumping classes. The resolver's version-aware sort (with date-suffix
stripping) ensures the highest clean version wins.

**Bad ❌ — broad unbounded globs** like `claude-*` or `gpt-*`. These cross
class boundaries (Opus and Haiku both match `claude-*`) and will silently
swap a premium role to a budget model when the provider reorders its list.
Avoid them outside of `model: "*"` for user-managed providers like Ollama.

**No trailing `*` on ANY OpenAI-family candidate.** The ChatGPT backend serves
a `-fast` sibling for every model (`gpt-5.6-terra` AND `gpt-5.6-terra-fast`).
A trailing `*` matches both, they tie on version, and the tie-break prefers the
LONGER name — so `gpt-?.?-terra*` silently selects `-fast`. Suffix-free, the
SAME glob resolves to `gpt-5.6-terra` on *both* backends, which is what lets one
glob vocabulary serve the pay-per-use API and the ChatGPT subscription alike.
Same shape as `gpt-5.6-sol-fast` on GitHub Copilot: whenever a backend ships a
suffixed sibling, a class glob will find it.

> The preset `tier_ladder` is the one place that KEEPS its `*`. A candidate
> glob **selects** one model (narrow is right — it is how `-fast` is excluded);
> a ladder glob **classifies** a model already chosen (broad is right — a user
> who hand-pins `gpt-5.6-terra-fast` must still land on the terra rung).
> In-family ceiling substitution uses the caller's exact model, not that broad
> classification glob. This prevents an unrequested fast-sibling substitution.
> ChatGPT caller contexts use the canonical OpenAI ladder unless a custom preset
> explicitly declares a backend-specific ladder.

**`openai-chatgpt` is `openai` to the resolver.** It is a separate provider
MODULE (the OAuth/ChatGPT-subscription backend) — same models, different bill —
so on its own `find_provider_by_type` would match it neither by name nor via
the module-type fallback, and a matrix naming only `provider: openai` gave a
ChatGPT-only user **zero** routing (0/13 roles on `balanced`, 2026-09-07).

The fix is `PROVIDER_FAMILY_ALIASES` in `resolver.py`: `provider: openai` now
satisfies either backend, trying the API key across all mounts first and the
subscription second. So **write `provider: openai` and nothing else** — never a
separate `openai-chatgpt` candidate (49 of those were added and then removed
the same day; `tests/test_single_provider_coverage.py::test_no_matrix_names_the_chatgpt_backend_directly`
now refuses them) and never a separate `openai-chatgpt` matrix. One candidate,
one glob vocabulary, one `reasoning_effort` key, both bills. The alias is
directional: `provider: openai-chatgpt` does NOT match a plain `openai` mount,
because a curator who names the subscription backend explicitly means it.

**Anchor the generation digit on Gemini.** A `gemini-*-...` glob also matches
the `gemini-omni-*` lane, and because `omni` has no leading digit run the
version-aware sort ranks it ABOVE the numbered models. Measured 2026-09-07:
`gemini-*-flash-preview` resolved to `gemini-omni-flash-preview`, not
`gemini-3-flash-preview` — and separately missed gemini-3.5/3.6/3.7/3.8-flash
entirely, because Google dropped the `-preview` suffix from the Flash lane.
`gemini-[3-9]*-flash` fixes both and additionally excludes the 2.x ids that
reject `thinking_level`.

| Pattern | What it matches | What it excludes |
|---------|----------------|-----------------|
| `claude-opus-*` | all Opus versions | Sonnet, Haiku |
| `claude-sonnet-*` | all Sonnet versions | Opus, Haiku |
| `claude-haiku-*` | all Haiku versions | Opus, Sonnet |
| `gemini-[3-9]*-pro-preview` | Pro-tier previews, generation 3+ | Flash, Flash-Lite, Image, `*-customtools`, 2.x, `gemini-omni-*` |
| `gemini-[3-9]*-flash` | Flash-tier, generation 3+ | Flash-Lite, Image, TTS, 2.x, `gemini-omni-*` |
| `gemini-[3-9]*-flash-lite` | Flash-Lite-tier, generation 3+ | Flash, TTS, 2.x, `gemini-omni-*` |
| `gpt-[0-9].[0-9]` | any single-digit major.minor base (e.g. `gpt-5.5`, `gpt-6.0`) | all suffix variants (-sol, -terra, -luna, -mini, -pro, -nano), dated snapshots |

> `gpt-[0-9].[0-9]` is **no longer used by any shipped matrix** (removed
> 2026-09-07). It existed as a pre-5.6 migration fallback paired under each
> tier glob; with `gpt-5.6-terra` / `gpt-5.6-luna` live on both the openai and
> github-copilot providers, falling back to gpt-5.5 bought nothing. The pattern
> is documented here because it remains correct for a user override that wants
> the base alias explicitly.
| `gpt-?.?-sol*` | any dotted-version sol / flagship tier (e.g. `gpt-5.6-sol`) | base, terra, mini, nano, luna, pro |
| `gpt-?.?-terra*` | any dotted-version terra / mid tier (e.g. `gpt-5.6-terra`) | base, sol, mini, nano, luna, pro |
| `gpt-?.?-terra` | legacy standard Terra IDs for custom overrides; no longer a stock candidate | everything above, **plus `-fast` variants and dated snapshots** |
| `gpt-[6-9]*-luna` | standard dotted or whole-generation Luna IDs, generation 6–9 — **the shipped form** | pre-6 and other named tiers, **plus `-fast` variants and dated snapshots** |
| `gpt-?.?-luna*` | any dotted-version luna / cheap-fast tier (e.g. `gpt-5.6-luna`) | base, terra, mini, nano, sol, pro |
| `gpt-?.?-mini*` | any dotted-version mini (e.g. `gpt-5.4-mini`) | base, pro, nano, sol, luna, `gpt-5-mini` (no dot) |
| `gpt-?.?-nano*` | any dotted-version nano | base, mini, pro, sol, luna |

**Pinned names** remain appropriate when:

1. The provider has no static fallback for `list_models()`. `github-copilot`
   raises `ProviderUnavailableError` if both the SDK and the disk cache are
   unavailable (still true at provider v2.7.0, `models.py:215`).

   **The resolver supports a glob + pin pair when a curator wants catalogue
   freshness plus an offline path.** `_resolve_glob` does not propagate a
   listing failure — it catches, logs, and returns `None`, so resolution falls
   through to the next candidate. Put the class glob first and the newest known
   pin immediately after: the glob auto-tracks releases when listing is
   reachable, and the exact pin still resolves when it is not because it never
   calls `list_models()`.

   This is a supported general resolver shape, not the policy of
   [`routing/copilot.yaml`](../routing/copilot.yaml). That matrix deliberately
   uses one exact `github-copilot` pin per role and no globs, so its model
   selections are updated manually. A second exact candidate on the same
   installed provider would not be fallback: the first exact pin resolves
   without existence-checking and stops candidate traversal. A real fallback
   needs a candidate on a different provider.

   ⚠️ Do NOT use `gpt-?.?-sol*` on Copilot: it resolves to `gpt-5.6-sol-fast`,
   which the API labels *"Internal only"* (two ids tie at 5.6, longer name
   wins). Use `gpt-[0-9].[0-9]`, or pin the tier explicitly.
2. A specialized model does not follow its family's naming pattern, so no
   class glob expresses it. Example: `gemini-3-pro-image` ("Nano Banana Pro"),
   the flagship image model — it shares no suffix with the text lanes.

   ⚠️ The name to use is `gemini-3-pro-image`, NOT `nano-banana-pro-preview`.
   The latter shipped in these matrices until 2026-09-07 and appears in no
   first-party Google source and in no `list_models()` response; it survived
   only because an exact name bypasses the listing filter and is passed
   straight to the API. Avoid `*-preview` image ids generally —
   `gemini-3-pro-image-preview` and `gemini-3.1-flash-image-preview` are both
   past their announced shutdown date.
3. The `*-latest` aliases. Exact names like `gemini-pro-latest` are safer than
   globs because they reach the API even when the listing endpoint is
   unreachable.

The only universal free-pass glob is `model: "*"` for providers like Ollama
where users choose their own models.

### Fallback Between Candidates Is Narrower Than It Looks

`resolve_model_role()` walks a role's candidates in order and skips one only
when its provider is not installed, or when its model is a glob that matches
nothing. An exact pin whose provider *is* installed is never existence-checked:
it resolves verbatim and the walk stops there.

Later candidates therefore protect against an uninstalled provider or an
unmatched glob. They do not protect against a retired model ID or any runtime
failure — nothing is retried once a candidate resolves.

A role whose candidates are all exact pins on one installed provider uses its
first candidate and nothing else. Real fallback needs a candidate on a
*different* provider; the caller's `model_role` list falls back across roles,
not across models.

### Provider choice validation is not concrete model compatibility

A matrix `config.reasoning_effort` is an **operator default** — a
caller-supplied effort wins.

`tests/matrix_validation_rules.yaml` checks the value against a **provider-wide**
vocabulary, keyed on `provider` alone. It cannot see whether the pinned *model*
advertises that level, so an effort that is legal for the provider but
unsupported by the model passes that vocabulary check. The shared Haiku guard
additionally checks concrete model/backend compatibility before returning a plan;
other provider-specific request validation remains the provider's responsibility.

That file's header also records which of those lists are provider-derived and
which are only "the set already in use across the shipped matrices". Read the
levels from the installed provider before pinning one.

> **github-copilot only.** Once the model catalogue has loaded, an unadvertised
> effort is omitted from the request and reported as a `ChatResponse.degradation`
> — logged at INFO for an operator default, WARNING for a caller-supplied value.
> A mis-typed effort is dropped the same way, not rejected, so it fails as a
> quiet no-op. List a model's levels with:
>
> ```bash
> amplifier provider models github-copilot
> ```

### Provider-Specific Naming

These rows group model families. Providers may use different names
or pin different versions. Always use the provider's native format.

| Model | anthropic | openai | gemini | github-copilot |
|-------|-----------|--------|--------|----------------|
| Claude Sonnet 4.x | `claude-sonnet-*` (glob) | — | — | `claude-sonnet-4.6` (pin) |
| Claude Opus 4.x | `claude-opus-*` (glob) | — | — | `claude-opus-4.8` (pin) |
| Claude Haiku | `claude-haiku-*` (glob) | — | — | `claude-haiku-5.5` (pin) |
| GPT mid-tier (terra) | — | legacy caller classification only | — | no stock Terra pin |
| GPT base / pre-5.6 migration fallback | — | `gpt-[0-9].[0-9]` (glob) | — | — |
| GPT flagship (sol) | — | exact `gpt-6.1-sol` | — | exact `gpt-6.2-sol` |
| GPT cheap-fast (luna) | — | `gpt-[6-9]*-luna` (glob, **no trailing `*`**) | — | exact `gpt-6-luna` |
| GPT-5.x mini | — | `gpt-?.?-mini*` (glob) | — | pinned, e.g. `gpt-5.4-mini` |
| Gemini Pro | — | — | `gemini-[3-9]*-pro-preview` (glob) | — |
| Gemini Flash | — | — | `gemini-[3-9]*-flash` (glob) | — |
| Gemini Image | — | — | `gemini-3-pro-image` (exact) | — |

> **CRITICAL — naming formats:** Anthropic uses **hyphens** (`claude-sonnet-4-6`)
> while GitHub Copilot uses **dots** (`claude-sonnet-4.6`). Mixing these up causes
> silent resolution failures — the candidate won't match any installed model.

### Model Blacklist

The following models must **never** appear in any matrix file:

| Model | Reason |
|-------|--------|
| `gpt-4.1` | Deprecated; replaced by gpt-5.x family |
| `claude-opus-4.6-fast` | Not a real model; confused with claude-opus-4-6 |
| `claude-opus-4-6-fast` | Not a real model; no "fast" variant of Opus exists |
| `gpt-5.2` | Superseded by gpt-5.4 in the March 2026 rollout |
| `gpt-5.2-pro` | Superseded by gpt-5.4-pro in the March 2026 rollout |
| `gpt-5.3-codex` | Codex line consolidated back into base gpt-5.x; no longer a separate model for routing |

If a blacklisted model appears in a PR, reject and request replacement with a valid alternative.

### Required Roles

Every matrix **must** define `general` and `fast`. All 13 roles should be present in multi-provider matrices (`balanced.yaml`, `quality.yaml`, `economy.yaml`). Single-provider matrices may omit roles that the provider cannot fill.

### balanced.yaml as Reference

The `balanced.yaml` matrix is the canonical reference for model selection. When creating or updating other matrices:

- Use `balanced.yaml` as the starting template
- Verify your matrix covers at least the same roles
- Deviate from `balanced.yaml` only where the matrix philosophy demands it (e.g., `economy.yaml` trades quality for cost)

---

## Deriving Per-Provider Matrices

Single-provider matrices (e.g., `anthropic.yaml`, `openai.yaml`) are derived from `balanced.yaml` using this 5-step process:

1. **Start from balanced.yaml** — Copy the full role structure as your starting point.
2. **Filter to one provider** — For each role, keep only candidates from the target provider. Remove all other provider entries.
3. **Fill gaps with provider equivalents** — If a role has no candidates after filtering, find the provider's closest equivalent model and add it.
4. **Add glob fallback** — For roles where the provider may introduce new models, consider adding a glob fallback as the last candidate (e.g., `claude-sonnet-*`).
5. **Validate with tests** — Run `python -m pytest tests/` to ensure the matrix passes all structural validation.

---

## When to Refresh

Matrix refreshes are triggered when any of the following occur:

- A major model release from any provider (e.g., new Claude or GPT version)
- A model deprecation or retirement announcement
- Significant benchmark score changes on Artificial Analysis
- A new Weather Report edition from StrongDM
- User-reported resolution failures or quality regressions
- Quarterly scheduled review (even if no triggers)

Follow this 6-step refresh process:

1. **Review triggers** — Identify what changed and which roles are affected.
2. **Benchmark check** — Compare the new model against current candidates on Artificial Analysis.
3. **Update balanced.yaml first** — Make changes in the canonical reference matrix.
4. **Propagate to derived matrices** — Update `quality.yaml`, `economy.yaml`, and single-provider matrices following their respective philosophies.
5. **Run the full test suite** — Execute `python -m pytest tests/` across all test files.
6. **Update the `updated` date** — Set the `updated` field in every modified matrix to today's date.

---

## Checklist for Matrix Updates

- [ ] `general` and `fast` roles are defined
- [ ] `updated` field reflects today's date
- [ ] `provider` uses module type names (not full module identifiers)
- [ ] Candidates are ordered by preference (best first)
- [ ] `config` is only present where needed
- [ ] No blacklisted models (see [Model Blacklist](#model-blacklist))
- [ ] No duplicate candidates within the same role
- [ ] Provider-specific naming correct (anthropic hyphens, copilot dots)
- [ ] Tests pass: `python -m pytest tests/`
- [ ] Verified with `amplifier routing show`
