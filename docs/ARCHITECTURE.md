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
2. Implement Three.js renderer consuming `scene_manifest.json`.
3. Add Playwright screenshot/frame capture and FFmpeg encoding.
4. Add asset provider interfaces for image and TTS.
5. Add evaluator, targeted scene retries and human approval gates.
