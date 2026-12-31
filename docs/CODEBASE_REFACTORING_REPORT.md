# Aevora Refactoring Report

## Status

The repository audit and the first incremental refactoring milestone are
complete. The full maintainability initiative is **not yet complete**: the
largest remaining persistence, CLI, evaluator, and renderer responsibilities
are documented below and in `CODEBASE_QUALITY_AUDIT.md`. No commit or push was
made.

## 1. Problems identified

The audit found a sound subsystem architecture, but several central modules
combined orchestration and infrastructure concerns:

- `ProjectStore` combined schema DDL, connection lifecycle, and state
  operations for projects, assets, compositions, rendering, evaluation,
  repairs, and events. It had no explicit schema-version migration mechanism.
- `VideoProject` combined project operations, media workflows, rendering, and
  composition orchestration.
- The CLI registered many command families in one module.
- Evaluation, composition, and browser-renderer modules combined multiple
  separable responsibilities.
- File hashing and media validation logic was duplicated at subsystem
  boundaries.
- Python type-checking was not configured; several service/CLI boundaries had
  weak annotations. The Node renderer used assertions after shallow JSON
  validation.
- Architecture documentation described implemented capabilities as future
  milestones.

The detailed issue register, risk/complexity estimates, test gaps, security and
reliability observations, and roadmap are in
[`CODEBASE_QUALITY_AUDIT.md`](./CODEBASE_QUALITY_AUDIT.md).

## 2. Changes implemented

- Added `ProjectRenderService` to own render-manifest loading, render
  checkpointing, cache validation, and render orchestration. `VideoProject`
  retains its `render()` and `has_render_scenes()` facade methods.
- Added `ProjectCompositionService` to own composition configuration,
  workspace asset selection, hashing/resume, and FFmpeg orchestration.
  `VideoProject.compose()` remains the SDK entry point.
- Moved the composition output-path resolver to the composition module and
  updated its direct test import.
- Added an explicit SQLite connection context that preserves transaction
  commit/rollback behavior and always closes the connection. Read paths,
  initialization, and transactions use it.
- Moved the unchanged SQLite DDL into `persistence_schema.py`; existing schema
  names and `CREATE TABLE/INDEX IF NOT EXISTS` behavior are preserved.
- Added regression tests for deterministic connection closure and repeated
  schema initialization preserving existing project data.
- Fixed all six baseline Ruff findings.
- Updated `docs/ARCHITECTURE.md` to distinguish implemented capabilities from
  known limitations and future work.

## 3. Files created, modified, and removed

### Created

- `docs/CODEBASE_QUALITY_AUDIT.md`
- `docs/CODEBASE_REFACTORING_REPORT.md`
- `src/aevora/core/persistence_schema.py`
- `src/aevora/rendering/service.py`
- `src/aevora/compositor/service.py`

### Modified

- `docs/ARCHITECTURE.md`
- `src/aevora/core/persistence.py`
- `src/aevora/sdk.py`
- `src/aevora/__init__.py`
- `src/aevora/agents/scriptwriter.py`
- `src/aevora/core/orchestrator.py`
- `tests/test_compositor.py`
- `tests/test_orchestrator.py`
- `tests/test_persistence.py`
- `tests/test_providers_assets.py`
- `tests/test_registry.py`

### Removed

None.

## 4. Before-and-after module organization

| Responsibility | Before | After |
| --- | --- | --- |
| Render workflow | Mixed into `sdk.py` / `VideoProject` | `rendering/service.py`; SDK methods delegate through `ProjectRenderService` |
| Project composition workflow | Mixed into `sdk.py` / `VideoProject` | `compositor/service.py`; SDK method delegates through `ProjectCompositionService` |
| SQLite DDL | Embedded in `ProjectStore._initialise` | `core/persistence_schema.py`; store still owns connection and state transitions |
| SQLite connection cleanup | Implicit for read/initialization connections | Explicit `_connection()` context used by reads, initialization, and transactions |
| Public SDK surface | `VideoProject.render`, `has_render_scenes`, and `compose` | Preserved; callers and CLI continue to use the same methods |

The extracted services are cohesive orchestration boundaries, not line-count
splits. Existing project file formats, cache identities, persisted state
transitions, and output behavior were not intentionally changed.

## 5. Oversized files addressed

Line counts below compare the audit baseline with the current worktree:

| File | Baseline | Current | Outcome |
| --- | ---: | ---: | --- |
| `src/aevora/sdk.py` | 758 | 375 | Render and composition orchestration extracted; SDK now acts as a smaller public facade |
| `src/aevora/core/persistence.py` | 1,130 | 986 | Schema DDL and connection lifecycle clarified; the store remains oversized and still owns several state families |

The persistence module is not considered fully decomposed. The following
baseline files were reviewed but not refactored in this milestone:

- `src/aevora/cli.py` — 574 lines
- `src/aevora/rendering/node/src/browser.ts` — 507 lines
- `src/aevora/evaluator/service.py` — 469 lines
- `src/aevora/compositor/pipeline.py` — 424 lines
- `tests/test_evaluator.py` — 382 lines
- `tests/test_providers_assets.py` — 380 lines
- `src/aevora/rendering/node/package-lock.json` — 521 lines; generated lock metadata, not a source refactor target

The two large test modules and generated lockfile should not be split merely
to satisfy a size threshold.

## 6. Architectural improvements

- Render and composition workflows now have separate owners while retaining
  the stable SDK facade used by CLI and evaluator call sites.
- The schema definition has a single focused home; persistence connection
  handling is explicit and shared.
- Repeated schema initialization was tested against persisted project data.
- Architecture documentation now reflects implemented workflow persistence,
  rendering, composition, media, evaluation, and repair behavior.
- The static internal-import scan covered 52 tracked/current Python modules
  after the changes and found no direct import cycles. Dynamic imports are not
  covered by this scan.

## 7. Test, lint, and type-check results

| Check | Result |
| --- | --- |
| Full Python suite: `.venv/bin/python -m pytest -q` | 59 passed |
| Persistence tests | 8 passed |
| Rendering integration tests | 8 passed |
| Composition and asset tests | 23 passed |
| Renderer `npm test` | TypeScript build and 3 tests passed |
| `.venv/bin/ruff check .` | Passed |
| `git diff --check` | Passed |
| Static internal Python import scan | 52 modules; 0 direct cycles |

Pytest emitted a `pytest-asyncio` warning because
`asyncio_default_fixture_loop_scope` is unset. It remains unresolved; the
project permits `pytest-asyncio>=0.23`, so adding a newer plugin-only setting
without aligning the supported dependency floor needs a separate decision.

No Python type checker is configured or was run. The renderer's strict
TypeScript build ran as part of `npm test`. Tests ran locally on Python 3.15.3;
the CI matrix's Python 3.12/3.13 jobs were not run from this worktree.

## 8. Remaining technical debt

- `ProjectStore` remains 986 lines and has no schema-version migration system.
  Database compatibility and migration tests must precede further storage
  decomposition.
- SDK media generation, narration/subtitle handling, and project/run
  orchestration remain in `sdk.py`.
- `cli.py` still combines command families and has no focused CLI test module.
- `browser.ts` still combines scene setup and browser protocol. Node request
  validation remains shallow, and browser page errors are logged rather than
  consistently failing the render.
- Evaluation and composition modules still mix several responsibilities.
- File hashing, PNG inspection, and ffprobe parsing have overlapping
  implementations that were identified but not consolidated.
- Python boundary annotations and type-checking are incomplete.
- External process timeouts, imported-media unknown-duration policy,
  optional Kokoro installation guidance, and conditional FFmpeg CI coverage
  remain open reliability/setup issues.
- The pytest-asyncio configuration warning remains.

## 9. Risks and recommended next milestones

1. **Persistence migration and decomposition (highest risk):** add fixtures
   representing existing project databases; define additive versioned
   migrations; test event/state atomicity, interrupted recovery, and
   concurrency before extracting additional table-family operations. Never
   rewrite or discard user workspace data.
2. **SDK media workflows:** extract narration/media and project-run
   orchestration behind existing `VideoProject` methods. Pin audio asset
   selection, WAV output, cache identities, and composed audio with tests.
3. **CLI organization:** add focused behavior/exit-code tests, then move command
   groups while preserving command names, options, output, and exit codes.
4. **Renderer boundary:** validate Node JSON at runtime and make fatal browser
   errors fail the render; test malformed requests and runtime failures before
   splitting scene construction/protocol code.
5. **Evaluation/composition and shared helpers:** isolate pure deterministic
   logic, then consolidate hashing/PNG/probe helpers only where caller policy
   remains explicit.
6. **Type/tooling and CI:** choose a compatible Python type checker, clarify
   supported interpreter/provider combinations, and make FFmpeg integration
   coverage explicit in CI.

Do not combine the persistence migration, SDK extraction, and CLI reorganization
into one change. Each should remain independently reviewable and tested.
