# Persistent Agent Runtime

## Data model

- `projects`: stable project identity, directory, prompt and aggregate status.
- `runs`: one execution attempt, with start/end timestamps and terminal status.
- `stages`: latest stage status, input fingerprint, attempt count and error.
- `checkpoints`: complete accumulated workflow state after a successful stage.
- `events`: append-only transition and recovery history.

All status changes and their corresponding event records are committed in the same SQLite transaction. SQLite uses WAL mode, foreign keys and a 30-second busy timeout.

## Stage execution

1. The orchestrator computes SHA-256 over the stage name and canonical JSON state.
2. If a checkpoint exists with the same fingerprint, it restores that state and skips the agent.
3. Otherwise, it records `running`, invokes the agent and validates that the result is a dictionary.
4. On success, it atomically stores the updated state checkpoint and marks the stage `completed`.
5. On exception, it records `failed` plus the error and re-raises it.
6. On the next run, a stage left `running` by a crashed process is changed to `pending` and retried.

Because each stage fingerprint includes the complete accumulated state, a changed upstream output causes later stage fingerprints to differ. Unaffected earlier stages remain reusable.

## Statuses

`pending`, `running`, `blocked`, `failed`, and `completed` are supported. `blocked` represents a prerequisite or human-approval gate; it is not treated as successful completion.

## Concurrency and durability

A per-project advisory file lock prevents two local processes from executing the same project concurrently. SQLite transactions use `BEGIN IMMEDIATE`; each state transition and event append is atomic. Generated JSON and media artefacts stay in the project directory, while the database stores state snapshots and metadata.

Rendering uses the same database and project lock. `render_scenes` stores a
scene's current input/renderer fingerprints, attempt and status;
`rendered_frames` stores each zero-based frame path and SHA-256 hash. A scene
fingerprint includes its canonical manifest, referenced asset bytes and
renderer configuration. Valid frame checkpoints are retained across an
interruption and reused on retry. A changed scene receives a new fingerprint;
unrelated scene checkpoints are not invalidated. Rendering is also recorded as
a normal `rendering` workflow stage and append-only scene events.

## Agent handover

A new process or different agent needs only the project ID, project directory and runtime database. It can inspect `videoforge status` and `videoforge events`, then call `videoforge resume`. No in-memory agent conversation is required to restore completed stages. Provider credentials and model availability remain local runtime configuration and are not stored in checkpoints.

## Known boundaries

- Checkpoint serialisation currently supports VideoForge's `ScriptDocument` and `SceneManifest` models plus ordinary JSON-compatible values. Add a registered codec before persisting new custom model types.
- A process crash during an agent call causes that stage to run again. Agent calls should therefore be side-effect-free or independently idempotent.
- The lock uses `fcntl`, appropriate for the project's macOS/Linux local-first target.
- The database is not a substitute for backing up generated project artefacts.
