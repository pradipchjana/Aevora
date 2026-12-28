# Multimodal providers and project assets (v0.5)

## Implemented providers

| Modality | Provider | Status in this environment | Output |
|---|---|---|---|
| Image | `local` | Interface and capability error; no diffusion model/backend detected | None; no placeholder files |
| TTS | `local-say` | macOS `say` and installed voice entries detected. Synthesis output could not be validated from the restricted agent shell | WAV when the host speech service is available |
| Music | `local` | Interface and capability error; no local music model detected | None; user audio import is supported |

Ollama remains the text provider for script and storyboard generation. Its text
chat API is not treated as an image generator. Ollama was installed but its
service could not be reached in the implementation environment. No image or
music model download is attempted.

The contracts live in `videoforge.providers.*.base`; providers declare
modality, locality, generation support and options. `ProviderRegistry` selects
providers by modality and ID. Providers return a `MediaResult` only after
creating media. The `local-say` adapter enumerates installed macOS voices,
creates AIFF with `say`, converts it to PCM WAV with `afconvert`, and validates
the WAV duration. It supports voice, language-derived voice choice, speed and
sample rate.

## Configuration

Project configuration is JSON to match the rest of the project formats. Put
`providers.json` in the project directory:

```json
{
  "providers": {
    "image": {"provider": "local", "model": null},
    "tts": {"provider": "local-say", "model": null, "voice": null},
    "music": {"provider": "local", "model": null}
  },
  "generation": {"reuse_existing_assets": true, "max_retries": 2}
}
```

Provider IDs can be overridden with `VIDEOFORGE_IMAGE_PROVIDER`,
`VIDEOFORGE_TTS_PROVIDER`, and `VIDEOFORGE_MUSIC_PROVIDER`. Models are not
invented or selected automatically. Generation retries only provider failures
explicitly classified as transient; schema, capability and validation failures
are not retried.

## CLI

```bash
videoforge providers list
videoforge providers check
videoforge generate narration <project-id>
videoforge generate narration <project-id> --scene scene_01
videoforge generate narration <project-id> --text "A single spoken segment"
videoforge generate narration <project-id> --voice Samantha --speed 175
videoforge generate images <project-id> --prompt "A nebula texture" --width 1024 --height 1024
videoforge generate music <project-id> --prompt "Quiet ambient underscore" --duration 30
videoforge generate music <project-id> --file ./music.wav
videoforge assets list <project-id>
videoforge assets validate <project-id>
videoforge compose <project-id>
```

Image and music generation commands fail with a capability explanation until a
working provider is registered. `generate music --file` imports existing audio
into project assets. TTS project generation follows storyboard scene order and
creates scene narration assets plus a concatenated project narration WAV. A
project-level narration or music asset is automatically offered to the v0.4
compositor when `videoforge compose` runs.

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

Scene narration and project narration are wired into the compositor. Imported
music is also wired into composition. Generated image assets have a stable
provider/result/asset contract but are not automatically inserted into scene
documents: scene geometry remains the Three.js renderer's responsibility, and
texture references still need to be assigned to a scene document. There is no
automatic asset planner yet. These are known gaps because no local image or
music generation model was available to test end-to-end.

## Troubleshooting

- **TTS provider unavailable:** macOS requires `say` and `afconvert`; inspect
  voices with `videoforge providers check`. A listed voice does not guarantee
  that system speech synthesis can create output; the adapter verifies the
  output and reports synthesis/conversion failures.
- **No image provider:** install and configure a local diffusion backend, then
  implement/register its provider adapter. VideoForge does not substitute
  Ollama text generation or create dummy images.
- **No music provider:** import an existing file with `videoforge generate
  music <project-id> --file <path>` or register a local music adapter.
- **Changed prompt/settings:** a new request hash causes regeneration; inspect
  `videoforge assets list <project-id>` for prior asset records.
- **Corrupt/missing asset:** `videoforge assets validate <project-id>` reports
  the failure. Re-run the matching generation command to create a new valid
  asset; the old file is not overwritten.
