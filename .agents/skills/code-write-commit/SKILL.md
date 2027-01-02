---
name: code-write-commit
description: Implement and refactor Aevora code, improve consistency incrementally, and prepare clean commits when the user asks.
---

# Code, refactor, and commit

Use this skill for changes to Aevora's Python SDK and CLI, providers, persistence,
renderers, compositor, tests, and project configuration.

## Working principles

1. **Preserve the user’s scope and existing work.** Read `git status` before
   editing. Treat unrelated and uncommitted changes as owned by the user. Never
   reset, overwrite, or stage them as part of the task.
2. **Follow behavior through its real boundaries.** Before changing a symbol,
   inspect its callers, data model, configuration path, tests, and user-facing
   docs. Use `rg` to find references instead of assuming one file owns a
   behavior.
3. **Keep ownership clear.** Put orchestration in services, external I/O at
   subsystem edges, and reusable logic in small cohesive functions. Keep
   `Aevora` and `VideoProject` as stable facades. Extract a module when it gives
   a responsibility a clear owner; do not split code just to meet a line count.
4. **Make data contracts explicit.** Use concrete types at public and subsystem
   boundaries. Treat Pydantic models as the Python source of truth for scene
   documents, keep TypeScript contracts aligned, and validate untrusted input
   where it enters a subsystem. Avoid `Any`, unchecked assertions, and silent
   fallback when a narrow type or clear error is practical.
5. **Make side effects visible and failures useful.** Prefer pure transformations
   for logic that can be pure. Keep filesystem, process, database, and network
   work explicit. Invoke subprocesses with argument arrays, validate paths
   against their project root, and raise errors that identify the failed
   operation without exposing credentials.
6. **Preserve durable behavior.** For database, cache, renderer, or file-format
   changes, identify compatibility effects first. Keep transactions and events
   atomic. Make migrations additive and backward compatible. Update fingerprints
   when render inputs change, and retain CLI/API behavior unless the user asks
   for a change.
7. **Improve conventions locally.** Match the surrounding code unless it is
   part of the requested cleanup. Use the configured Ruff rules and strict
   TypeScript build. Don’t add a formatter, type checker, abstraction layer, or
   mass reformat without a concrete benefit. Avoid unrelated cleanup in feature
   changes.
8. **Keep configuration and docs truthful.** Preserve the documented precedence
   between environment variables and project config. Never commit `.env`, keys,
   generated workspace data, databases, or media. Update the relevant README or
   subsystem docs when commands, supported formats, defaults, or limitations
   change.

## Implementation flow

- Turn the request into observable behavior and note compatibility constraints.
- Inspect the target code and nearby tests; identify the smallest cohesive
  change that satisfies the behavior.
- Implement through existing interfaces where possible. Add a new interface or
  dependency only when it removes real coupling or supplies a needed capability.
- When verification is requested, run the narrowest relevant check first, then
  the broader suite when the change crosses subsystem boundaries. Common checks
  are `python -m pytest`, `ruff check .`, and `npm test` in
  `src/aevora/rendering/node`.
- Review the final diff for scope, contract changes, error behavior, generated
  files, and secrets. Report exact checks run and any failures; don’t imply an
  unrun check passed.

## Commit flow

Only create a commit when the user explicitly asks for one. A request to write
code or to add this skill does not by itself authorize committing or pushing.

When a commit is requested:

- Recheck `git status` and stage only the files for the requested change by
  explicit path. Never use `git add -A` in a worktree with unrelated changes.
- Inspect `git diff --cached` and verify no local environment, credential,
  generated, or unrelated files are included. Run requested checks before the
  commit.
- Use a concise Conventional Commit subject: `<type>(<scope>): <imperative
  summary>`. Choose a truthful type such as `feat`, `fix`, `refactor`, `test`,
  `docs`, or `chore`. Add a short body when it explains a non-obvious reason,
  compatibility decision, or migration.
- Commit only the reviewed staged change. Do not push, amend another person’s
  commit, or rewrite history unless the user separately asks.
- Afterward, report the commit hash, subject, checks run, and remaining
  limitations.
