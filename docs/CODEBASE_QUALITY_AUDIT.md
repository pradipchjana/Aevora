# Aevora Codebase Quality Audit

## Scope and baseline

This is a code-quality and maintainability audit, not a proposal to redesign
Aevora or add product capabilities. It covers tracked Python and TypeScript
implementation, tests, project configuration, CI, and current documentation.
Generated project data and dependency contents are not refactoring targets.

Audit baseline: branch `main`, commit `38065794` (`ci: test Python and renderer
across supported versions`), with a clean worktree. The local interpreter was
Python 3.15.3; CI currently exercises Python 3.12 and 3.13. These are baseline
observations, not a claim that every supported platform or environment was
tested.

| Check | Baseline result |
| --- | --- |
| `.venv/bin/python -m pytest -q` | 57 passed |
| Renderer `npm test` | TypeScript build and 3 tests passed |
| `.venv/bin/python -m pytest -q -rs tests/test_compositor.py` | 9 passed; FFmpeg was available on the audit host |
| `.venv/bin/ruff check .` | 6 existing findings, all reported as fixable |
| `.venv/bin/ruff check --select F .` | Passed |
| Static internal Python import scan | 49 tracked modules scanned; no direct import cycles found |
| Editor diagnostics | No errors reported |

The pytest-asyncio plugin also warned that
`asyncio_default_fixture_loop_scope` is unset. The local test pass on Python
3.15.3 does not replace CI coverage for the declared Python versions.

## 1. Architectural assessment

Aevora has a coherent local-first vertical architecture:

1. The Typer CLI and public SDK create/open projects and invoke workflows.
2. Agents use provider interfaces to produce planning data.
3. Pydantic scene documents form a strict boundary before rendering.
4. The Python renderer adapter invokes a strict-TypeScript Node/Playwright
   renderer.
5. Composition delegates FFmpeg work to an adapter.
6. Asset, workflow, render, evaluation, and repair state is persisted in
   SQLite, with related state transitions and events generally written in
   transactions.

This is a meaningful separation of external providers, rendering, composition,
evaluation, and persistence. The main maintainability pressure is not a lack of
architecture; it is that a few central modules have grown into broad
orchestration/facade modules, while validation and file/media helpers are
duplicated at subsystem boundaries. Public SDK and CLI behavior, along with
existing project databases and workspace files, are compatibility constraints.

No direct internal Python import cycle was found in a static scan of 49 tracked
modules. This scan cannot detect dynamic imports or runtime cycles. There is no
evidence supporting a whole-project architectural rewrite.

## 2. Tracked files exceeding 300 lines

Counts are tracked-file line counts. Thresholds are strict (`>300`, `>500`,
`>700`). The lockfile is listed for inventory but is generated dependency
metadata, not a source module to split.

### Over 700 lines

| Lines | File | Main responsibilities |
| ---: | --- | --- |
| 1,130 | `src/aevora/core/persistence.py` | SQLite schema initialization, serialization, transactions, project/run lifecycle, recovery, asset jobs, composition jobs, render checkpoints, evaluation, repair, events, and status queries |
| 758 | `src/aevora/sdk.py` | Public SDK, provider setup/selection, media generation/import, narration assembly/subtitles, rendering, composition, project creation/opening, and render checkpoint orchestration |

### Over 500 lines

Includes the two files above.

| Lines | File | Main responsibilities |
| ---: | --- | --- |
| 574 | `src/aevora/cli.py` | Project, render, compose, provider, asset, evaluation, repair, and reporting commands |
| 507 | `src/aevora/rendering/node/src/browser.ts` | Three.js scene/material setup, animation, frame rendering, overlays, and browser message protocol |
| 521 | `src/aevora/rendering/node/package-lock.json` | Generated Node dependency lockfile; retain as lock metadata |

### Over 300 lines

Includes the files above, excluding the lockfile's non-source role.

| Lines | File | Main responsibilities |
| ---: | --- | --- |
| 469 | `src/aevora/evaluator/service.py` | Deterministic and vision evaluation, caching/fingerprinting, record mapping, persistence, and repair orchestration |
| 424 | `src/aevora/compositor/pipeline.py` | Composition input validation, scene timeline, FFmpeg graph construction/execution, audio/subtitle handling, and output validation |
| 382 | `tests/test_evaluator.py` | Evaluation, video-validation, caching, and repair coverage |
| 380 | `tests/test_providers_assets.py` | Provider and asset-manager coverage across several modalities and failure paths |

`src/aevora/assets/manager.py` (295 lines) and
`src/aevora/evaluator/validators/video.py` (285 lines) are below the threshold
but close enough to warrant responsibility review. They should not be split
solely to meet a line-count target.

## 3. Findings and recommended boundaries

Risk describes the likelihood/impact of a behavior or compatibility regression
if the recommendation is implemented. Complexity estimates the work for a
careful, tested refactor, not the initial investigation.

| Location and symbol | Finding and why it matters | Recommended solution | Risk | Complexity |
| --- | --- | --- | --- | --- |
| `src/aevora/core/persistence.py`: `ProjectStore`, `_initialise`, `recover_interrupted`, and table-specific methods | One class owns schema creation, transaction policy, project/run state, multiple job lifecycles, recovery, event writes, and reporting. `recover_interrupted` separately resets six kinds of in-progress records and emits events, so state/event behavior is easy to make inconsistent. Schema creation uses `CREATE TABLE IF NOT EXISTS` but there is no explicit schema-version migration path. `_connect()` connections are closed explicitly by `_transaction`, but `with self._connect()` in initialization and read paths only applies SQLite transaction context behavior; it does not itself close the connection. The lock implementation uses POSIX `fcntl`. | First add compatibility tests for existing DBs, recovery, and transaction/event atomicity. Then introduce an explicit connection-closing helper and a schema-versioned, additive migration mechanism. Extract cohesive persistence responsibilities behind the existing `ProjectStore` API only where transactions and ownership remain clear; preserve current DB files and state transitions. Document supported lock platforms or introduce a portable lock strategy only if Windows support is required. | High | High |
| `src/aevora/sdk.py`: `VideoProject`, `_render_locked`, `generate_narration`, `Aevora` | The public facade currently combines project lifecycle, provider configuration, asset workflows, audio assembly, render orchestration/checkpointing, and composition. `_render_locked` is a large multi-step orchestration path with persistence and filesystem side effects. The untyped `VideoProject.__init__` weakens the most central public boundary. Narration concatenation accumulates WAV frame data before writing, which can consume memory proportional to the narration length. | Preserve `Aevora`/`VideoProject` as backward-compatible facades. Extract a small number of cohesive use-case components (render orchestration, media/narration workflow, composition) with explicit typed dependencies, leaving methods as delegating public entry points. Add a long-narration memory regression test before changing WAV assembly. | High | High |
| `src/aevora/cli.py`: command functions and shared reporting | A single module registers many unrelated command families and repeats exception-to-message/exit handling. This increases navigation cost and makes CLI behavior difficult to test independently. CLI command names, options, output, and exit codes are public interfaces. | Split command registration by existing command group while retaining the root Typer app and exact CLI surface. Centralize only genuinely shared presentation/error handling. Add focused CLI tests for representative success, user error, and exit-code behavior before moving commands. | Medium | Medium |
| `src/aevora/rendering/node/src/browser.ts` and `src/aevora/rendering/node/src/cli.ts`: `validateRequest`, browser event handlers, `render` | Browser rendering, scene setup, animation, overlays, and message protocol share one large file. The Node entry point accepts `unknown` JSON but then uses shallow checks and assertions to treat it as a full `RenderRequest`/`SceneDocument`. Python validates scenes before invoking this process, but direct CLI inputs still cross a runtime boundary. Page errors and failed browser responses are written to stderr and rendering can continue, potentially returning frames after a runtime failure. | Separate scene construction from the browser message/frame protocol along cohesive boundaries. Add runtime guards for the fields the Node process consumes, without duplicating every Python rule unnecessarily. Capture fatal page errors and fail the render rather than returning success-shaped output. Test malformed input and browser runtime failure; retain strict TypeScript compilation. | Medium | Medium |
| `src/aevora/evaluator/service.py`: `EvaluatorService.evaluate`, `evaluate_with_vision`, `repair`, `validate_assets_for_records` | The service owns evaluation/cache fingerprints, deterministic and optional vision flows, record conversion, persistence, and repair dispatch. The evaluation and repair lifecycles have different side effects and test concerns; changes to either are hard to isolate in the same module. | Keep evaluation result contracts and service-facing API stable. Separate repair orchestration from evaluation only after tests pin cache invalidation, persisted results, and repair/resume behavior. Keep deterministic checks independent of optional vision dependencies. | Medium-high | Medium-high |
| `src/aevora/compositor/pipeline.py`: `Compositor.compose`, `scene_timeline` | The module combines request/config validation, timeline assembly, filter-graph construction, FFmpeg execution, subtitles/audio, and output verification. This makes the graph behavior difficult to test in isolation. A second ffprobe implementation also exists in `src/aevora/evaluator/validators/video.py`, with overlapping parsing but different validation needs. | Extract timeline and filter-graph construction as pure functions/modules only where their inputs and outputs are stable. Share a small ffprobe parsing layer only if both callers can preserve their distinct error/check semantics. Keep process invocation and output validation explicit. Add graph-level tests and retain real FFmpeg integration coverage. | Medium | Medium |
| `src/aevora/assets/manager.py`: `AssetManager`, `file_sha256`, media probing/validation | The manager coordinates provider retry/job state, output validation, hashing, imports, and duration probing. This remains a plausible cohesive asset boundary, but it is close to 300 lines and repeats file-hash/PNG validation concerns found in rendering/composition. | Keep the manager facade; move only shared file/media primitives to a neutral utility after confirming callers and tests. Avoid a broad “one helper per operation” extraction. Make unknown duration/probe behavior explicit for imported media so failures do not surface only at composition time. | Medium | Low-medium |
| `src/aevora/agents/storyboard.py`: `_normalize_render_aliases` | A long normalization routine handles aliases/defaults and fallback render content in addition to storyboard planning. This blends input compatibility normalization with defaults that can affect what the renderer displays; such implicit defaults are difficult to reason about and regression-test. | Separate pure legacy-alias normalization from render-default policy, with tests that lock down current output for old manifests. Preserve current behavior unless a separately approved product change is made. | Medium | Medium |
| `src/aevora/assets/manager.py:file_sha256`, `src/aevora/rendering/backend.py:sha256_file`, `src/aevora/compositor/pipeline.py` output hashing; PNG validation in renderer and compositor | Similar file hashing and PNG signature/dimension checks are implemented in multiple places. Divergent chunk sizes, validation rules, or error messages can cause cache and validation disagreements. | Introduce only small shared file-hash and PNG-inspection utilities in a dependency-neutral location; keep caller-specific policy and messages at call sites. Add shared fixtures for malformed/truncated PNGs and hashes. | Low-medium | Low |
| `src/aevora/evaluator/validators/video.py:validate_video` and `src/aevora/compositor/ffmpeg.py:FFmpeg.probe` | Both invoke ffprobe and parse stream/format metadata, but request different metadata and expose different error semantics. The duplicated subprocess/JSON parsing may drift; unifying whole validators would couple evaluation policy to composition. | If refactoring, share a narrow typed probe result/parser and keep evaluator checks and composition requirements separate. Do not merge the two public behaviors into one generic validator. | Low-medium | Low-medium |
| `src/aevora/providers/base.py`, `src/aevora/sdk.py`, `src/aevora/evaluator/service.py`, and `src/aevora/cli.py` | Typing is uneven at boundaries: SDK constructor fields, evaluator `project`/`vision`, CLI report helpers, and some provider-health/config data are weakly annotated or generic. There is no configured Python type checker, so annotations currently have no repository-wide enforcement. Pydantic scene contracts are a strong exception and should remain the validation source of truth. | Add concrete annotations and small result types at high-value public and provider boundaries first. Choose a type checker only after checking its compatibility with current code; avoid broad `Any`-to-model rewrites during file extraction. Keep Python and TypeScript contract validation responsibilities explicit. | Medium | Medium |
| `src/aevora/rendering/backend.py:render_frames`, `src/aevora/compositor/ffmpeg.py:FFmpeg.run`, renderer `render` | External process invocations do not consistently impose an execution timeout. A stuck Node/browser or FFmpeg process can hold an SDK/CLI operation indefinitely. The Node renderer logs page errors and continues, compounding the chance of a misleading result. | Define timeouts at process boundaries only after establishing realistic render/composition durations and cancellation behavior. Ensure timeout failures mark the relevant stage/job failed and preserve actionable stderr. Add bounded-process tests; do not add an arbitrary short global timeout. | Medium | Medium |
| `src/aevora/sdk.py:_provider_settings`, `src/aevora/providers/tts/kokoro.py`, `pyproject.toml:[project.optional-dependencies].tts` | TTS defaults to Kokoro, but the optional `kokoro` and `soundfile` dependencies are only declared for Python `<3.13`. On newer supported Python versions a fresh install may not have the default provider's dependencies. Provider checks can report availability, but setup guidance must make the version/provider distinction clear. | Document the supported Kokoro install range and how to select the available local `say` provider. Keep provider selection explicit and fail early with a helpful setup message; do not silently change the default provider as part of a refactor. | Medium | Low |
| `docs/ARCHITECTURE.md` | The “MVP boundary” and “Next milestones” still describe workflow persistence, rendering, and evaluation as future work, despite those capabilities being implemented and documented later in the same file. The multimodal section also says image/music contracts fail because no local models were available, which is not a reliable current capability summary. Contradictory docs make architecture and setup harder to trust. | Rewrite the top-level status/roadmap to distinguish implemented behavior from known limitations and future work. Cross-check against the SDK, provider checks, README, and CLI before documenting provider availability. | Low | Low |
| `tests/`, `.github/workflows/`, `pyproject.toml`, `src/aevora/rendering/node/package.json` | Current tests cover useful core flows, but there are no focused CLI tests; no schema-upgrade test because no migration mechanism exists; crash recovery/event atomicity and cross-platform lock behavior are lightly covered. FFmpeg integration tests are conditional on the host binary, and CI does not explicitly guarantee FFmpeg availability. Node tests cover animation but do not directly exercise malformed JSON or fatal browser errors. The pytest-asyncio loop-scope warning is unresolved. | Add tests immediately before touching their corresponding boundaries. Make CI's external-tool coverage explicit (install/verify FFmpeg for an integration job, or clearly report a skipped integration category). Configure the async fixture loop scope and exercise CLI/renderer failure contracts. | Medium | Medium |

## 4. Code quality and project hygiene

### Python and interfaces

- Pydantic is used effectively for render-ready scene documents, but other
  configuration and persisted results often use loose dictionaries. Tighten
  types at stable boundaries rather than replacing all dictionaries at once.
- `MediaProvider` and LLM provider contracts exist, and provider registration
  is centralized. Provider health results still use generic mappings, limiting
  how consistently the CLI can interpret them.
- The core modules generally propagate operation errors. Transaction code
  rolls back and re-raises; asset retry logic records failures and preserves
  errors. Avoid adding broad fallback behavior while refactoring.
- There are multiple configuration sources (project JSON and environment
  variables). `.env.example` is a template; configuration is read from the
  process environment rather than automatically loaded from that file. Keep
  this explicit in setup documentation.

### TypeScript and renderer

- TypeScript strict checking is enabled and the renderer build passes.
- No `any`/`as any` occurrences were found in the targeted renderer scan.
  Runtime assertions from JSON and browser messages do remain; these are
  trust-boundary validation issues rather than a general TypeScript style
  problem.
- Browser and Playwright lifecycle cleanup is present in the normal render
  path. The Node renderer is loopback-bound and uses argument arrays for
  subprocess execution, which are useful existing safety properties.
- Renderer process failures and browser page errors should be surfaced as
  operation failures, not only stderr diagnostics.

### Tooling, dependencies, and repository hygiene

- Ruff is configured; the six baseline findings are:
  `I001` in `src/aevora/__init__.py`,
  `src/aevora/agents/scriptwriter.py`,
  `tests/test_orchestrator.py`, and `tests/test_registry.py`;
  `UP012` in `src/aevora/core/orchestrator.py`; and
  `SIM117` in `tests/test_persistence.py`.
- No Python type checker, ESLint, Prettier, or actionlint configuration was
  found. The Node package provides strict TypeScript build and tests, not a
  separate lint/format tool. Avoid adding overlapping formatters without a
  concrete need.
- Python dependencies use minimum-version ranges without a Python lockfile.
  Node dependencies are pinned by `package-lock.json`. This makes Python
  dependency resolution less reproducible than the renderer installation.
- The tracked/generated-data policy is already intentional: local workspace,
  output/assets, environments, secrets, and database files are ignored, and CI
  checks that local runtime state is not tracked. Keep refactoring tests and
  fixtures isolated from user workspace data.
- No unused-import/undefined-name findings were reported by Ruff's `F`
  selection. No dependency should be removed solely because a static scan
  suggests it is unused; optional imports and entry points need caller checks.

## 5. Security and reliability assessment

Positive existing controls:

- FFmpeg and renderer processes are invoked using argument arrays rather than
  shell command strings.
- The Node asset server binds to `127.0.0.1` on an ephemeral port and checks
  resolved paths remain within the Three.js asset directory.
- Render-ready scenes are validated by strict Pydantic models before the
  normal Python-to-Node call.
- Project-generated media and databases are local workspace data and are not
  intended to be committed; the repository's ignore/CI checks support that.

Items to address or explicitly constrain:

- Direct Node JSON input is only shallowly checked before type assertions.
  Harden that boundary even though the normal caller is the Python SDK.
- Renderer page errors are logged but not necessarily fatal, and long-running
  subprocesses do not consistently have timeouts. Both can create hangs or
  success-shaped incomplete output.
- SQLite persistence is the most sensitive area: there is no explicit schema
  migration/version strategy, and lock portability is tied to `fcntl`.
- Imported audio can have unknown duration when neither supported probe path
  succeeds. Define whether unknown metadata is acceptable at import or should
  fail validation before composition.
- No evidence of committed secrets, unsafe shell-string process invocation,
  or broad import cycles was found in the reviewed tracked code. This is a
  maintainability/reliability audit, not a penetration test.

## 6. Recommended module boundaries

These are candidate boundaries, not a mandate to create a module for every
responsibility:

1. **Persistence:** keep `ProjectStore` as the stable public persistence
   facade. Separate schema/migrations and connection lifecycle first. Split
   table families only where transaction ownership and event atomicity remain
   obvious; do not create one repository class per table by default.
2. **SDK:** keep `Aevora` and `VideoProject` as compatibility facades. Put
   render orchestration, media/narration workflows, and composition workflows
   behind typed collaborators, extracting only where responsibilities and
   side effects are independently testable.
3. **CLI:** retain the root Typer app and command surface; register current
   project/provider/assets/generation/evaluation commands from cohesive command
   modules.
4. **Renderer:** keep `contracts.ts` authoritative for TS types. Separate
   scene construction from browser initialization/message handling and
   make the Node input guard explicit.
5. **Evaluation:** keep structured evaluation models and deterministic checks
   separate from optional vision integration and repair orchestration. Preserve
   cache invalidation and persisted lifecycle semantics.
6. **Composition and media helpers:** isolate pure timeline/filter-graph
   construction and narrowly shared hashing/PNG/probe helpers. Preserve
   caller-specific media policy and errors.
7. **Tests:** split large test modules by behavior only when doing the
   corresponding implementation work; keep fixtures small and avoid test-only
   abstractions that obscure inputs.

## 7. Prioritized refactoring roadmap

| Priority | Work | Required guardrails |
| --- | --- | --- |
| 0 — documentation and baseline | Correct architecture/status documentation; fix the six existing Ruff findings; pin pytest-asyncio fixture loop scope; document Python/provider setup and the actual FFmpeg CI contract. | No behavior changes. Record exact commands and CI results. |
| 1 — targeted reliability | Add tests for Node request validation/browser errors, explicit SQLite connection closure, CLI exit behavior, and imported-media probe policy. Add process timeouts only with measured/defined cancellation semantics. | Preserve CLI/API output and current projects. Keep each change separately testable. |
| 2 — persistence (highest risk) | Add database compatibility/migration tests; make connection/schema lifecycle explicit; extract cohesive table-family operations only after transaction and event behavior is pinned. | Back up/fixture existing DBs; additive migrations only; test recovery, event atomicity, concurrency, and interrupted runs. Do not rewrite or delete project data. |
| 3 — SDK facade | Type public/internal boundaries and extract render, media/narration, and composition orchestration behind the existing SDK surface. Address narration memory use with regression coverage. | Compare output manifests, files, cache keys, events, and CLI results before/after. No public command/API renames. |
| 4 — command and subsystem decomposition | Split CLI command modules; then address evaluator/compositor/browser boundaries and shared file helpers in small changes. | Keep deterministic and integration tests; no arbitrary line-count target or broad abstraction layer. |
| 5 — remaining maintainability | Reassess dependency graph, optional provider setup, CI matrix/tooling, test module structure, and docs after the substantive refactors. | Add tooling only when it provides a non-duplicative check. Report unsupported platforms rather than implying cross-platform compatibility. |

### High-risk changes requiring separate milestones

- **Persistence refactor:** must be its own milestone after audit. Any schema
  change needs an explicit backward-compatible migration plan and fixture
  coverage for existing databases. Do not combine it with SDK or CLI changes.
- **SDK decomposition:** preserve public imports, constructor behavior, CLI
  integration, project file layout, asset cache identities, and persisted
  events. This is a set of incremental extractions, not a replacement facade.
- **Platform/locking changes:** `fcntl` is an implementation constraint, not
  permission to claim support for additional operating systems. Make that a
  separate platform decision if Windows support is desired.

## 8. Audit conclusion

Aevora already has useful subsystem boundaries and a passing functional
baseline. The clearest maintainability debt is concentrated in the SQLite
store and SDK facade, followed by command registration, evaluation, rendering,
and composition. The safest approach is to add behavior-focused regression
coverage first, retain the current public facades and persisted data formats,
then extract cohesive responsibilities one subsystem at a time. The next
implementation work should start with the smallest reliability fix that can be
fully covered, before beginning the high-risk persistence or SDK decomposition.
