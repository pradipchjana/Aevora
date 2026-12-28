# VideoForge

A local-first, extensible agentic SDK for video production. VideoForge generates a structured video plan using a local Ollama model and can render versioned 3D scene manifests to PNG frames with Three.js.

## Requirements

- macOS on Apple Silicon
- Python 3.12+
- Node.js 20+ and npm (for rendering)
- Ollama installed and running
- A model already pulled locally (`ollama list` shows the exact model tag)

## Install

```bash
unzip videoforge-starter.zip
cd videoforge-starter
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Set `OLLAMA_MODEL` to the exact tag shown by `ollama list`. The starter reads environment variables directly; it does not automatically load `.env`.

```bash
ollama list
export OLLAMA_MODEL="<installed-model-tag>"
videoforge doctor
videoforge create "A 45-second 3D explainer about how black holes bend light"
```

Generated project files are written beneath `workspace/`.

### Install the rendering backend

```bash
cd src/videoforge/rendering/node
npm ci
npm run build
npx playwright install chromium
```

See [Three.js rendering](docs/RENDERING.md) for the versioned scene schema,
project layout, CLI, cache behavior, and troubleshooting.

### Encode an MP4

Install FFmpeg (including `libx264` and `ffprobe`) and compose rendered scenes:

```bash
# macOS
brew install ffmpeg

videoforge compose <project-id>
videoforge compose --project <project-id> --output output/final.mp4 --resume
videoforge status <project-id>

videoforge providers list
videoforge providers check
videoforge generate narration <project-id>
videoforge generate music <project-id> --file ./music.wav
videoforge assets list <project-id>
videoforge assets validate <project-id>
```

The default output is `<project-dir>/output/final.mp4`. Composition reads the
existing scene frame directories and persists job state in the runtime SQLite
database. See [Video compositor](docs/COMPOSITOR.md) for audio, transitions,
validation and troubleshooting.

For the complete prompt-to-MP4 procedure, see
[End-to-end process](docs/VIDEOFORGE_PROCESS.md).

For local multimodal provider setup, generation commands, asset reuse, and
provider limitations, see [Multimodal providers](docs/PROVIDERS.md).

## Python API

```python
import asyncio
from videoforge import VideoForge

async def main():
    forge = VideoForge(model="qwen3:8b")
    project = await forge.create(
        "A 45-second 3D explainer about how black holes bend light"
    )
    result = await project.run()
    print(result.manifest_path)

asyncio.run(main())
```

## Persistent runtime (v0.2)

The runtime database is stored at `workspace/.videoforge/runtime.sqlite3` (SQLite WAL mode). It contains projects, runs, stage attempts, checkpoints and an append-only event log. Each completed stage saves a serialised snapshot of the accumulated workflow state. The stage input fingerprint is SHA-256 over the stage name and canonical state; a checkpoint is reused only when that fingerprint matches. A changed upstream result therefore invalidates downstream work naturally.

```bash
# Inspect a project's stage state
videoforge status <project-id>

# Inspect its execution history
videoforge events <project-id> --limit 50

# Resume; completed, unchanged stages are loaded from SQLite
videoforge resume <project-id>
```

`VideoForge.open(project_id)` reopens a project in Python. `VideoProject.run()` is safe to call again: it recovers stages left in `running` by a previous crashed process, then reuses valid checkpoints. A per-project OS file lock prevents concurrent local runs. Failed stages are retried on the next run; blocked stages can be recorded explicitly through `ProjectStore.block_stage`.

The database stores workflow state, not generated media blobs. Stage artefacts remain in the project directory. Keep the database and project directory together when backing up or moving a project.

## Current scope

- Custom agent abstraction and registry
- Async Ollama chat adapter
- Script and storyboard agents
- Validated Pydantic scene-manifest contract
- Sequential workflow orchestration with explicit state
- SQLite checkpoints, run/stage status, append-only event history and resume support
- Input-sensitive checkpoint reuse and per-project process locking
- Local project files and JSON artefacts
- Mock mode for tests and offline development
- Versioned Three.js scene manifest and deterministic frame evaluation
- Headless Chromium PNG capture with scene/frame checkpoints and resume
- CLI render, per-scene selection, frame ranges and rendering status
- FFmpeg MP4 composition, timeline validation and resumable composition jobs
- Provider registry and SQLite-indexed project assets
- macOS `say` narration adapter and imported music assets
- Explicit unavailable-provider checks for image and music generation

Not yet implemented: local image/music generation backends and autonomous scene-manifest revision.

## Design rules

1. Agents return structured data; they do not render media themselves.
2. The orchestrator owns execution order, retries and state transitions.
3. Every stage writes a durable artefact.
4. Model providers and media tools are replaceable adapters.
5. Never regenerate the entire project when one scene needs revision.

## Evaluate and repair output (v0.6)

Evaluate deterministic manifest, rendered frame, asset, audio, and optional MP4 checks:

```bash
videoforge evaluate <project-id>
videoforge evaluate <project-id> --scene scene_001
videoforge evaluate <project-id> --assets
videoforge evaluate <project-id> --video
videoforge repair <project-id> --resume
videoforge quality-report <project-id>
videoforge status <project-id>
```

Evaluation reports and repair attempts are persisted in the project SQLite runtime. Repairs
are limited to isolated scene rerender, narration regeneration, and recomposition actions;
unavailable providers and manifest edits are reported for manual action. See
[Autonomous evaluator](docs/EVALUATOR.md) for checks, scoring, policy, and limitations.
