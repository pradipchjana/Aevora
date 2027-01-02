# Aevora

A local-first, extensible agentic SDK for video production. Aevora generates a structured video plan using a local Ollama model and can render versioned 3D scene manifests to PNG frames with Three.js or Blender.

## Requirements

- macOS, Windows, or Linux
- Python 3.12+
- Node.js 20+ and npm (for Three.js rendering)
- Blender (optional, for Blender rendering)
- Ollama installed and running
- A model already pulled locally (`ollama list` shows the exact model tag)

## Install

```bash
unzip aevora-starter.zip
cd aevora-starter
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Edit `.env` and set `OLLAMA_MODEL` to the exact tag shown by `ollama list`.
The app loads `.env` automatically. This setup uses local Ollama and local media
providers, so it does not require API keys. Relative `AEVORA_WORKSPACE` paths
are anchored to the `.env` file, so invoking Aevora from another directory
still uses the same workspace.

```bash
ollama list
aevora doctor
aevora create "A 45-second 3D explainer about how black holes bend light"
```

Generated project files are written beneath `workspace/`.

### Install the rendering backend

```bash
cd src/aevora/rendering/node
npm ci
npm run build
npx playwright install chromium
```

See [Three.js rendering](docs/RENDERING.md) for the versioned scene schema,
project layout, CLI, cache behavior, and troubleshooting.

For Blender rendering, install Blender with `brew install blender` on macOS;
see [Scene rendering](docs/RENDERING.md) to use generated scene documents or
render a Blender-authored `.blend` file.

To use a live Blender MCP add-on, install the optional client with
`pip install -e ".[blender-mcp]"`, then configure `blender-mcp.json` in the
project. See [Scene rendering](docs/RENDERING.md) for the loopback safety
requirement and headless fallback behavior.

### Encode an MP4

Install FFmpeg (including `libx264` and `ffprobe`) and compose rendered scenes:

```bash
# macOS
brew install ffmpeg

aevora status <project-id>
aevora providers list
aevora providers check
aevora render <project-id> --renderer blender
aevora generate narration <project-id>
aevora generate music <project-id> --prompt "Calm underwater cinematic ambience" --duration 45 --provider procedural
aevora generate music <project-id> --file ./music.wav
aevora compose <project-id>
aevora compose --project <project-id> --output output/final.mp4 --resume
aevora assets list <project-id>
aevora assets validate <project-id>
aevora assets import-model <project-id> --file ./models/submarine.glb
```

The default output is `<project-dir>/output/final.mp4`. Composition reads the
existing scene frame directories and persists job state in the runtime SQLite
database. See [Video compositor](docs/COMPOSITOR.md) for audio, transitions,
validation and troubleshooting.

For the complete prompt-to-MP4 procedure, see
[End-to-end process](docs/AEVORA_PROCESS.md).

For local multimodal provider setup, generation commands, asset reuse, and
provider limitations, see [Multimodal providers](docs/PROVIDERS.md).

Blender rendering uses the same validated scene documents as the Three.js renderer.
Install Blender and make `blender` available on `PATH`, or set
`AEVORA_BLENDER_PATH` to its executable. Procedural music generation is built in
and local; it creates a simple synthesized backing track rather than an AI-generated
or recorded composition.

For a summary of the languages, libraries and local tools used by the project,
see [Technologies](docs/TECHNOLOGIES.md).

## Python API

```python
import asyncio
from aevora import Aevora

async def main():
    forge = Aevora(model="qwen3:8b")
    project = await forge.create(
        "A 45-second 3D explainer about how black holes bend light"
    )
    result = await project.run()
    print(result.manifest_path)

asyncio.run(main())
```

## Persistent runtime (v0.2)

The runtime database is stored as the hidden file `workspace/.aevora.sqlite3` (SQLite WAL mode), beside the per-project folders. Each project has one folder, `workspace/<project-id>/`; project locks live inside that folder. The database contains project records, runs, stage attempts, checkpoints and an append-only event log. Each completed stage saves a serialised snapshot of the accumulated workflow state. The stage input fingerprint is SHA-256 over the stage name and canonical state; a checkpoint is reused only when that fingerprint matches. A changed upstream result therefore invalidates downstream work naturally. Existing workspaces are migrated from `workspace/.aevora/runtime.sqlite3` on the next app start.

```bash
# Inspect a project's stage state
aevora status <project-id>

# Inspect its execution history
aevora events <project-id> --limit 50

# Resume; completed, unchanged stages are loaded from SQLite
aevora resume <project-id>
```

`Aevora.open(project_id)` reopens a project in Python. `VideoProject.run()` is safe to call again: it recovers stages left in `running` by a previous crashed process, then reuses valid checkpoints. A per-project OS file lock prevents concurrent local runs. Failed stages are retried on the next run; blocked stages can be recorded explicitly through `ProjectStore.block_stage`.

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
- Optional Blender rendering of generated or Blender-authored scenes
- CLI render, per-scene selection, frame ranges and rendering status
- FFmpeg MP4 composition, timeline validation and resumable composition jobs
- Provider registry and SQLite-indexed project assets
- Kokoro and macOS `say` narration providers, plus imported music assets
- Narration-aligned SRT captions, timed imported sound effects, procedural background music, music ducking, loudness normalization and checks
- Explicit unavailable-provider checks for image and dedicated sound-effect generation

Not yet implemented: a local image-generation backend and autonomous scene-manifest revision.

## Design rules

1. Agents return structured data; they do not render media themselves.
2. The orchestrator owns execution order, retries and state transitions.
3. Every stage writes a durable artefact.
4. Model providers and media tools are replaceable adapters.
5. Never regenerate the entire project when one scene needs revision.

## Evaluate and repair output (v0.6)

Evaluate deterministic manifest, rendered frame, asset, audio, and optional MP4 checks:

```bash
aevora evaluate <project-id>
aevora evaluate <project-id> --scene scene_001
aevora evaluate <project-id> --assets
aevora evaluate <project-id> --video
aevora repair <project-id> --resume
aevora quality-report <project-id>
aevora status <project-id>
```

Evaluation reports and repair attempts are persisted in the project SQLite runtime. Repairs
are limited to isolated scene rerender, narration regeneration, and recomposition actions;
unavailable providers and manifest edits are reported for manual action. See
[Autonomous evaluator](docs/EVALUATOR.md) for checks, scoring, policy, and limitations.


The Python package, CLI, environment variables, and runtime directory use the Aevora name.
