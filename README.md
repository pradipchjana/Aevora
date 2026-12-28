# VideoForge

A local-first, extensible agentic SDK for video production. The first milestone generates a structured 3D video plan using a local Ollama model. Rendering is deliberately an adapter boundary: the next milestone connects the scene manifest to a Three.js renderer and FFmpeg.

## Requirements

- macOS on Apple Silicon
- Python 3.12+
- Ollama installed and running
- A model pulled locally, e.g. `ollama pull qwen3:8b`

## Install

```bash
unzip videoforge-starter.zip
cd videoforge-starter
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Set the model in `.env` or pass it to the SDK. The starter uses environment variables without requiring a dotenv dependency; export them in your shell if needed.

```bash
export OLLAMA_MODEL=qwen3:8b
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

## Current scope

- Custom agent abstraction and registry
- Async Ollama chat adapter
- Script and storyboard agents
- Validated Pydantic scene-manifest contract
- Sequential workflow orchestration with explicit state
- Local project files and JSON artefacts
- Mock mode for tests and offline development

Not yet implemented: actual Three.js rendering, image diffusion, TTS, music generation, autonomous revision loops, and resumable checkpoints. These are explicit next milestones rather than pretend-working features.

## Design rules

1. Agents return structured data; they do not render media themselves.
2. The orchestrator owns execution order, retries and state transitions.
3. Every stage writes a durable artefact.
4. Model providers and media tools are replaceable adapters.
5. Never regenerate the entire project when one scene needs revision.
