# Multimodal providers and project assets (v0.5)

## Implemented providers

| Modality | Provider | Status in this environment | Output |
|---|---|---|---|
| Image | `local` | Interface and capability error; no diffusion model/backend detected | None; no placeholder files |
| TTS | `local-say` | macOS system speech; optional legacy provider | WAV when the host speech service is available |
| TTS | `kokoro` | Optional local inference; package and `espeak-ng` required | 24 kHz WAV |
| Music | `procedural` | Built-in deterministic local synthesis | Stereo WAV ambient backing track |
| Music | `local` | Import-only | Imported local audio |

Ollama remains the text provider for script and storyboard generation. Its text
chat API is not treated as an image generator. Ollama was installed but its
service could not be reached in the implementation environment. No image or
music model download is attempted. The procedural music provider uses a simple
local synthesizer; it is not an AI music model. Kokoro downloads model and voice
files from Hugging Face on first synthesis.

The contracts live in `aevora.providers.*.base`; providers declare
modality, locality, generation support and options. `ProviderRegistry` selects
providers by modality and ID. Providers return a `MediaResult` only after
creating media. The `local-say` adapter enumerates installed macOS voices,
creates AIFF with `say`, converts it to PCM WAV with `afconvert`, and validates
the WAV duration. It supports voice, language-derived voice choice, speed and
sample rate. Kokoro runs in-process using the Apache-2.0 licensed
`hexgrad/Kokoro-82M` model. It supports Hindi and English voices and produces
24 kHz WAV. Hindi requires `espeak-ng`. The provider check verifies the Python
package and `espeak-ng`, but does not download or verify model files; weights
and voice files are fetched from Hugging Face on first synthesis.

## Configuration

Project configuration is JSON to match the rest of the project formats. Put
`providers.json` in the project directory:

```json
{
  "providers": {
    "image": {"provider": "local", "model": null},
    "tts": {"provider": "kokoro", "model": "hexgrad/Kokoro-82M", "voice": "hf_alpha"},
    "music": {"provider": "procedural", "model": "aevora-synth-v1"}
  },
  "generation": {"reuse_existing_assets": true, "max_retries": 2}
}
```

Provider IDs can be overridden with `AEVORA_IMAGE_PROVIDER`,
`AEVORA_TTS_PROVIDER`, and `AEVORA_MUSIC_PROVIDER`. Procedural music accepts a
prompt, mood, genre, duration, intensity, and seed. Generation retries only provider failures
explicitly classified as transient; schema, capability and validation failures
are not retried.

Kokoro's published Python package supports Python 3.10-3.12. The current
environment uses Python 3.15, so create a compatible environment and install
the optional dependencies:

```bash
brew install python@3.12 espeak-ng
python3.12 -m venv .venv-kokoro312
source .venv-kokoro312/bin/activate
pip install -e ".[dev,tts]"
export PYTORCH_ENABLE_MPS_FALLBACK=1
```

The fallback variable enables MPS acceleration on Apple Silicon. Kokoro can
also run on CPU. Approve/cache model and voice downloads through Hugging Face
according to workplace policy. WhisperX word alignment is optional and can be
installed with
`pip install -e ".[audio]"`. It downloads alignment models on first use; cache
those only through an IT-approved model source.

## CLI

```bash
aevora providers list
aevora providers check
aevora generate narration <project-id>
aevora generate narration <project-id> --scene scene_01
aevora generate narration <project-id> --text "A single spoken segment"
aevora generate narration <project-id> --voice Samantha --speed 175
aevora generate narration <project-id> --provider kokoro --language hi --voice hf_alpha
aevora generate images <project-id> --prompt "A nebula texture" --width 1024 --height 1024
aevora generate music <project-id> --prompt "Calm underwater ambience" --duration 45 --provider procedural
aevora generate music <project-id> --file ./music.wav
aevora generate sound-effects <project-id> --file ./bubble.wav --at 12.4 --volume 0.6
aevora captions <project-id> --language hi
aevora assets list <project-id>
aevora assets validate <project-id>
aevora compose <project-id>
```

Image generation fails with a capability explanation until a working provider
is registered. Kokoro supports Hindi voices `hf_alpha`, `hf_beta`, `hm_omega`,
and `hm_psi`; English defaults to `af_heart`. The default procedural music
provider generates a simple deterministic ambient WAV; `generate music --file`
imports an existing audio file instead. Sound effects can be
imported with a video start time; a dedicated local text-to-sound provider is
not yet registered. `captions` aligns known scene narration with local WhisperX and
writes `captions.srt`. Composition embeds it as a selectable MP4 subtitle track
by default; `--subtitle-mode burn` burns captions into pixels and requires
FFmpeg's `subtitles`/libass filter. TTS project generation follows storyboard scene order and
creates scene narration assets plus a concatenated project narration WAV. A
project-level narration or music asset is automatically offered to the v0.4
compositor when `aevora compose` runs. The compositor also mixes timed sound
effects, ducks music under narration, encodes AAC, and normalizes audio to
configurable loudness and true-peak targets. The evaluator measures integrated
LUFS and true peak when FFmpeg is available.

## Asset store and recovery

Assets are written under `workspace/<project-id>/assets/<type>/`. SQLite stores
asset ID, type, project/scene association, path, MIME type, size, SHA-256,
provider/model, request configuration, status and duration. A canonical hash
over provider, model, type and request enables reuse. Reuse requires the file
to exist with the recorded size and hash. Different prompt/configuration hashes
create new immutable filenames, leaving previous valid files untouched.

Generation jobs and events are stored in `asset_jobs` and `events`. Interrupted
running jobs recover as pending. Rerunning the same command reuses a valid
completed asset or retries the failed request. `assets validate` checks file
integrity. No credentials are written to project configuration or events.

## Current integration boundary

Scene narration, imported music, timed imported effects, and subtitles are
wired into composition. Kokoro has not been validated against installed model
files in this environment. Generated image assets are not automatically
inserted into scene documents: scene geometry remains the Three.js renderer's
responsibility, and texture references still need to be assigned to a scene
document. A dedicated sound-effect generation provider and automatic asset
planner are not yet implemented.

## Troubleshooting

- **Kokoro unavailable:** use Python 3.10-3.12, install the `tts` extra, and
  install `espeak-ng` with Homebrew. The first synthesis downloads model and
  voice files from Hugging Face.
- **No image provider:** install and configure a local diffusion backend, then
  implement/register its provider adapter. Aevora does not substitute
  Ollama text generation or create dummy images.
- **Need a more expressive music track:** the procedural provider synthesizes
  simple ambient music locally; use `--file` to import a recorded soundtrack.
- **No sound-effect generator:** import approved audio with
  `aevora generate sound-effects <project-id> --file <path> --at <seconds>`.
- **Changed prompt/settings:** a new request hash causes regeneration; inspect
  `aevora assets list <project-id>` for prior asset records.
- **Corrupt/missing asset:** `aevora assets validate <project-id>` reports
  the failure. Re-run the matching generation command to create a new valid
  asset; the old file is not overwritten.
