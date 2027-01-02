# Aevora end-to-end process

This guide covers the local workflow from a prompt to a validated MP4. Aevora
stores one folder per project under `workspace/` by default. Shared runtime
state is in the hidden `workspace/.aevora.sqlite3` file.

## 1. Install requirements

Use Python 3.12 or newer. Install the package and development tools:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Install Node.js 20 or newer for the Three.js renderer. Install and build its
dependencies once:

```bash
cd src/aevora/rendering/node
npm ci
npm run build
npx playwright install chromium
cd ../../../../
```

Install FFmpeg with the `libx264` encoder and `ffprobe` available on `PATH`.
On macOS:

```bash
brew install ffmpeg
```

Aevora's planning commands use a local Ollama service. Start Ollama and
select an installed model, for example:

```bash
ollama list
export OLLAMA_MODEL="<installed-model-tag>"
aevora doctor
```

## 2. Create a project plan

Create a project from a prompt:

```bash
aevora create "A cinematic 3D explainer about black holes"
```

This writes `script.json`, `scene_manifest.json`, and `project.json` inside a
new `workspace/<project-id>/` directory. The scene manifest preserves the
storyboard order and contains scene IDs, durations, narration, visual
descriptions, and transitions.

Planning output may not yet contain renderer-ready scene documents. Each scene
that will be rendered needs a versioned Three.js document either in the
manifest's `render` field or at:

```text
workspace/<project-id>/scenes/<scene-id>/scene.json
```

The render document defines frame rate, resolution, duration, camera, objects,
lights, animation, and any local texture assets. See
[`RENDERING.md`](RENDERING.md) for its schema and example.

## 3. Render scenes

Render every renderable scene in manifest order:

```bash
aevora render <project-id>
```

To render one scene or an exclusive frame range:

```bash
aevora render <project-id> --scene scene_01
aevora render <project-id> --scene scene_01 --frames 0:60
aevora render <project-id> --renderer blender
```

Frames are written as numbered PNGs under each scene:

```text
workspace/<project-id>/scenes/<scene-id>/frames/frame_000000.png
```

The renderer records frame paths and SHA-256 hashes in SQLite. If rendering is
interrupted, run the same render command again or use:

```bash
aevora resume <project-id>
```

Valid unchanged frames are reused. Check progress and recent composition state
with:

```bash
aevora status <project-id>
aevora events <project-id>
```

## 4. Configure composition (optional)

Project-level defaults can be set in
`workspace/<project-id>/compositor.json`. For example:

```json
{
  "fps": 30,
  "crf": 20,
  "preset": "medium",
  "transition": "cut",
  "transition_duration": 0.5,
  "narration": "audio/narration.wav",
  "music": "audio/music.wav",
  "narration_volume": 1.0,
  "music_volume": 0.2,
  "audio_fade_in": 0.4,
  "audio_fade_out": 0.8,
  "loop_music": true,
  "duck_music": true,
  "loudness_target_lufs": -16,
  "true_peak_db": -1.5
}
```

Audio paths in this file are relative to the project directory. `transition`
can be `cut`, `fade`, or `crossfade`. CLI values override matching settings.
The output FPS and dimensions default to the first scene's values. If input
scenes have different dimensions, specify both `width` and `height` to request
explicit scaling.

Generate narration, import a music file as a separate asset, then align
subtitles to the generated narration:

```bash
aevora generate narration <project-id> --provider kokoro --language hi --voice hf_alpha
aevora generate music <project-id> --prompt "Calm underwater ambience" --duration 45
aevora generate music <project-id> --file ./music.wav
aevora captions <project-id> --language hi
```

Kokoro supports macOS and Apple Silicon, but the published package requires
Python 3.10-3.12. Install `espeak-ng` and Aevora's optional `tts` extra in a
compatible environment:

```bash
brew install python@3.12 espeak-ng
python3.12 -m venv .venv-kokoro312
source .venv-kokoro312/bin/activate
pip install -e ".[dev,tts]"
export PYTORCH_ENABLE_MPS_FALLBACK=1
```

The fallback enables MPS acceleration on Apple Silicon. Kokoro downloads its
model and voice files on first synthesis, so approve/cache those through
Hugging Face if required by workplace policy. The built-in procedural music
provider creates simple synthesized ambience locally; use `--file` to import a
recorded soundtrack instead. Word alignment requires the optional
WhisperX dependency and its local alignment model. Sound effects can be
imported with an explicit timeline start:

```bash
aevora generate sound-effects <project-id> --file ./bubble.wav --at 12.4 --volume 0.6
```

Imported effect assets are placed at their recorded times during composition.
A dedicated local text-to-sound generation provider is not yet registered.
Subtitles are embedded as a selectable MP4 track by default. Burn them into the
image with `aevora compose <project-id> --subtitle-mode burn` when FFmpeg has
the `subtitles`/libass filter.

## 5. Compose the MP4

Encode a final MP4 using the rendered frames:

```bash
aevora compose <project-id>
```

The default output is:

```text
workspace/<project-id>/output/final.mp4
```

Composition options can be supplied at the command line:

```bash
aevora compose <project-id> \
  --output output/final.mp4 \
  --fps 30 --width 1920 --height 1080 \
  --crf 20 --preset medium \
  --transition crossfade
```

Relative `--output` paths resolve inside the project directory. If a relative
path already includes the project path from the current directory (for example,
`workspace/<project-id>/output/final.mp4` from the repository root), Aevora uses
it directly rather than adding the project path twice.
The compositor validates frame names and continuity, PNG dimensions, scene
duration and timeline positions before invoking FFmpeg. It preserves manifest
scene order and does not skip incomplete scenes. The resulting MP4 is checked
with `ffprobe` for video stream, codec, pixel format, frame rate, resolution,
and duration before SQLite marks the job completed.

## 6. Resume and invalidation

If FFmpeg fails or the process is interrupted, retry:

```bash
aevora compose <project-id> --resume
```

Composition resumes from rendered frame files; it does not rerender scenes.
The runtime stores job status, timestamps, settings, frame paths and hashes,
audio hashes, output metadata, and errors in the SQLite `compositions` table.
Composition is reused only when its inputs/settings match and the existing
output hash is still valid. Changing a scene frame, audio or subtitle file,
sound-effect timing, transition, or encoding setting causes a new composition.
The final mix can duck music under narration, apply fades, and normalize to the
configured integrated loudness and true-peak targets.

## 7. Python API

The SDK exposes the same operation directly:

```python
from aevora import Aevora
from aevora.compositor import ComposeConfig

forge = Aevora()
project = forge.open("<project-id>")
result = project.compose(
    resume=True,
    config=ComposeConfig(
        fps=30,
        crf=20,
        transition="fade",
        narration="audio/narration.wav",
        music="audio/music.wav",
        narration_volume=1.0,
        music_volume=0.2,
        audio_fade_in=0.4,
        audio_fade_out=0.8,
        loop_music=True,
    ),
)
print(result)
```

## 8. Troubleshooting and current limits

- **FFmpeg not found:** install FFmpeg and verify `ffmpeg -version` and
  `ffprobe -version` work in the same shell used for Aevora.
- **`libx264` missing:** install an FFmpeg build with H.264 encoding support.
- **No renderable scenes:** add renderer scene documents under
  `scenes/<scene-id>/scene.json` or provide `render` documents in the manifest.
- **Missing frame / numbering error:** render the full scene from frame zero;
  composition requires a contiguous sequence beginning at zero.
- **Resolution or duration mismatch:** check render document resolution and
  FPS against the generated frame sequence. Explicitly set output width and
  height to scale differing scene sizes.
- **Renderer cannot start:** build the Node backend and install Playwright
  Chromium using the commands in step 1.
- **Audio ends early:** Aevora pads or trims audio to the video duration;
  check that audio paths and volume values are correct.

Audio generation (TTS/music providers), per-boundary transition selection,
audio ducking, and autonomous scene evaluation are not included. Crossfades
preserve total timeline duration by extending the final frame after overlap.
The v0.5 milestone is multimodal providers for local image generation, TTS,
and music adapters.
