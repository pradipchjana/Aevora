# VideoForge architecture notes

## MVP boundary

The first vertical slice is: prompt -> script JSON -> storyboard/scene manifest JSON.
This proves the SDK's model adapter, agent contracts, orchestration and durable artefacts before adding expensive media generation.

## Runtime contracts

- `Agent.run(state) -> updates`: pure-ish stage contract; return updates, do not mutate shared state.
- `LLMProvider.generate(system, prompt) -> str`: replaceable model interface.
- `SceneManifest`: stable contract between planning agents and rendering backends.

## Next milestones

1. Add an explicit workflow graph and stage status persistence in SQLite.
2. Render versioned scene documents with the TypeScript Three.js/Playwright
   backend. Python validates, orchestrates and persists each scene and frame
   in the existing SQLite runtime.
3. Add asset provider interfaces for image and TTS.
4. Add evaluator, targeted scene retries and human approval gates.

## Rendering boundary (v0.3)

The existing storyboard `SceneManifest` remains backward compatible and
describes planning data. Render-ready scenes use a separate strict Pydantic
`SceneDocument` (`schemaVersion: "1.0"`). Python validates and fingerprints
each scene, then sends a JSON request to the compiled strict-TypeScript Node
renderer. The renderer builds a Three.js scene, evaluates one or more absolute
timestamps, and captures PNGs from headless Chromium. Scene and frame metadata
is stored in the same `ProjectStore` database; no renderer-specific database is
created.

## Composition boundary (v0.4)

`videoforge.compositor` owns deterministic frame validation, timeline assembly,
and an FFmpeg adapter. It reads renderer PNGs in manifest scene order and does
not trigger rendering. FFmpeg command execution is isolated in `ffmpeg.py`;
composition inputs and settings are fingerprinted and job state plus events are
stored transactionally in the existing SQLite runtime. The output is validated
with ffprobe before the job is marked complete.
