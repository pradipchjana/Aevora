# Aevora architecture notes

## Current implementation

The original planning vertical slice is prompt -> script JSON -> storyboard
manifest. Aevora now also persists workflow state, renders versioned scenes,
composes video with FFmpeg, manages local/imported media assets, and evaluates
outputs with optional repair workflows. These capabilities share the project
workspace and SQLite runtime; they are not separate databases or services.

## Runtime contracts

- `Agent.run(state) -> updates`: pure-ish stage contract; return updates, do not mutate shared state.
- `LLMProvider.generate(system, prompt) -> str`: replaceable model interface.
- `SceneManifest`: stable contract between planning agents and rendering backends.

## Implemented capabilities

- Agent stages, checkpoints, run status, recovery, and events are persisted in
  SQLite.
- Versioned scene documents are validated by Python and rendered by the
  Three.js/Playwright or Blender backend through one renderer protocol.
- Blender rendering can use an optional live Blender MCP session or the
  headless Blender worker; both return frames to the existing checkpoint and
  FFmpeg composition pipeline.
- Deterministic frame/timeline composition and output verification use FFmpeg
  and ffprobe.
- Local narration providers and imported media are managed as project assets;
  available providers are reported by `aevora providers check`.
- Evaluation results and targeted repair attempts are persisted. Optional
  vision evaluation uses an Ollama adapter and does not automatically trigger
  repair.

## Known limitations and future work

- Local image- and music-generation models are not bundled/configured by
  default. Existing media can be imported; provider availability should be
  checked before generation.
- Automatic asset planning and image-to-scene assignment remain future work.
- SQLite schema creation is idempotent for the current schema, but there is no
  explicit versioned migration mechanism yet.
- Blender, MCP, Node.js, Playwright and FFmpeg are optional local dependencies;
  their availability is checked by the selected backend.
- Blender-only features (model import, motion blur, volumetrics) report an
  unsupported-backend error when selected with Three.js.

## Rendering boundary (v0.3)

The existing storyboard `SceneManifest` remains backward compatible and
describes planning data. Render-ready scenes use a separate strict Pydantic
`SceneDocument` (`schemaVersion: "1.0"`). Python validates and fingerprints
each scene, then dispatches structured frame requests through the renderer
protocol. Three.js builds a scene and captures PNGs from headless Chromium;
Blender uses either MCP or its headless worker. Scene and frame metadata is
stored in the same `ProjectStore` database; frame callbacks checkpoint
completed Blender frames during long renders.

## Composition boundary (v0.4)

`aevora.compositor` owns deterministic frame validation, timeline assembly,
and an FFmpeg adapter. It reads renderer PNGs in manifest scene order and does
not trigger rendering. FFmpeg command execution is isolated in `ffmpeg.py`;
composition inputs and settings are fingerprinted and job state plus events are
stored transactionally in the existing SQLite runtime. The output is validated
with ffprobe before the job is marked complete.

## Multimodal provider boundary (v0.5)

Media providers are selected through a modality/provider registry and declare
capabilities before generation. The asset manager hashes canonical requests,
validates outputs, writes files under the project, and persists metadata and
retry/recovery state in the existing SQLite runtime. macOS `say` plus
`afconvert` and the optional Kokoro provider provide local narration when their
dependencies are available. Background music uses a built-in procedural
synthesizer or an imported file. Image generation still needs a supported
backend. Blender is an optional renderer for the existing versioned scene
documents. Image-to-scene assignment and automatic asset planning remain
future work.

## Evaluation and repair boundary (v0.6)

`aevora.evaluator` runs deterministic manifest, PNG frame, asset hash/media,
WAV, and optional ffprobe checks. Results are structured, scored with severity
penalties, and stored in `evaluations`; repair decisions are stored separately
in `repair_attempts`. The service uses the existing project renderer,
narration provider, and compositor for narrowly scoped repairs. It does not
create another workflow engine. An optional Ollama vision adapter checks the
model's declared vision capability before submitting a sampled frame. Vision
evidence is low trust and cannot automatically trigger repair.
