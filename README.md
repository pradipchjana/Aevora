# VideoForge

A local-first, extensible agentic SDK for video production. The first milestone generates a structured 3D video plan using a local Ollama model. Rendering is deliberately an adapter boundary: the next milestone connects the scene manifest to a Three.js renderer and FFmpeg.

## Requirements

- macOS on Apple Silicon
- Python 3.12+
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

Not yet implemented: actual Three.js rendering, image diffusion, TTS, music generation and autonomous revision loops. These are explicit next milestones rather than pretend-working features.

## Design rules

1. Agents return structured data; they do not render media themselves.
2. The orchestrator owns execution order, retries and state transitions.
3. Every stage writes a durable artefact.
4. Model providers and media tools are replaceable adapters.
5. Never regenerate the entire project when one scene needs revision.
