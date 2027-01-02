# Aevora technologies

Aevora combines a Python SDK and persistent runtime with a small TypeScript
renderer. Media is kept in the project workspace and processing runs locally
when the required tools and models are installed.

## Runtime and application

| Technology | What it does | Why Aevora uses it |
| --- | --- | --- |
| Python 3.12+ | SDK, orchestration, persistence, providers, compositor and evaluator | Keeps project and pipeline logic in one accessible language and supports the existing async agent workflow. |
| Pydantic | Validates script, storyboard and render scene data | Catches malformed model output and invalid scene settings at stage boundaries before rendering. |
| HTTPX | Async HTTP client for Ollama and provider adapters | Supports local model APIs without binding core logic to one provider implementation. |
| Ollama | Local text model runtime used by the planning agents; optionally queried for vision capability | Keeps prompt-to-script and storyboard generation on the developer’s machine when a compatible model is installed. Models are not bundled or downloaded by Aevora. |
| Typer and Rich | Command-line parsing, tables and progress/status output | Gives the SDK a consistent CLI for planning, rendering, composition, generation and evaluation. |
| SQLite (Python standard library) | Stores projects, checkpoints, events, asset jobs, compositions, evaluations and repairs | Durable local state with no separate database server or mandatory hosted service. |
| SHA-256 (Python standard library) | Fingerprints stage inputs and media assets | Detects changed inputs, checks asset integrity and enables safe reuse of unchanged work. |

## Rendering

| Technology | What it does | Why Aevora uses it |
| --- | --- | --- |
| Node.js | Runs the renderer process called by the Python SDK | Provides the JavaScript runtime required by Three.js and Playwright. |
| TypeScript | Implements the renderer request handling and scene construction | Adds typed interfaces around renderer inputs and makes the JS renderer easier to maintain. |
| Three.js | Builds and renders 3D scenes | Provides a browser-based 3D engine for the SDK’s versioned scene documents. |
| Playwright with Chromium | Opens the local scene page and captures rendered frames | Produces frame images from the same browser rendering path used by Three.js, without a separate native rendering stack. |
| Blender | Optional local scene renderer | Renders the same validated scene documents to PNG frames in background mode. |

The Python layer validates scene documents, schedules frames and persists
render checkpoints. The TypeScript renderer handles Three.js scene rendering;
the optional Blender backend uses Blender's bundled Python API.

## Composition and quality checks

| Technology | What it does | Why Aevora uses it |
| --- | --- | --- |
| FFmpeg / `libx264` | Encodes frame sequences and optional audio into MP4 | A widely available local media tool with configurable codec, frame rate, resolution and quality. It is invoked using argument arrays through an adapter. |
| FFprobe | Reads encoded stream metadata | Confirms output streams, dimensions, frame rate and duration before a composition is recorded as complete or evaluated as valid. |
| Python image/audio validators | Check PNG structure and dimensions, frame brightness, WAV integrity, silence and clipping | Keep the basic evaluator deterministic and usable without a remote quality service or large model. |
| Optional Ollama vision model | Compares a sampled frame with its scene description when the selected model declares vision support | Adds optional visual evidence while keeping deterministic checks as the baseline. Aevora does not assume every Ollama model can accept images. |

FFmpeg and FFprobe are external executables, not Python dependencies. On
macOS, install them with `brew install ffmpeg`. The renderer’s Node dependencies
are in `src/aevora/rendering/node/package.json` and are installed with
`npm ci`.

## Provider and asset design

Image, narration and music providers use modality-specific interfaces and a
provider registry. The asset manager stores generated or imported files under
the project and records their provider, request configuration, size and hash
in SQLite. Local narration uses the macOS `say` and `afconvert` tools when
available. Image generation still requires a separately registered backend.
Background music can be generated with Aevora's built-in procedural WAV
synthesizer or imported from a local file; it is not AI music generation.

## Development tools

| Technology | Use |
| --- | --- |
| pytest and pytest-asyncio | Python unit and async tests, including mocked provider and FFmpeg behavior |
| Node test runner | Renderer-side animation tests |
| Ruff | Python linting and formatting |

The normal Python dependencies are declared in `pyproject.toml`; exact Node
package versions and lock data are kept beside the renderer.

GitHub Actions tests the renderer and Python suite on Python 3.12 and 3.13. It
also rejects tracked local environment files, databases, and generated
workspace data; test databases and media fixtures are created in temporary
directories.
