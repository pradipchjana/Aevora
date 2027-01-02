# Video compositor (v0.4)

## Install and run

Install FFmpeg with H.264 encoding and ffprobe available on `PATH`:

```bash
brew install ffmpeg
aevora render <project-id>
aevora compose <project-id>
aevora status <project-id>
```

Output defaults to `<project-dir>/output/final.mp4`. A relative `--output`
path is resolved inside the project; an absolute path is used directly.
Configuration can select `--fps`, `--width`, `--height`, `--crf` (0–51),
`--preset`, and `--transition cut|fade|crossfade`. Python callers can also
provide narration/music files and their volumes, fade durations and music loop
choice through `ComposeConfig`. Generate a local procedural music asset or
import a soundtrack before composition; the latest project-level music asset
is picked up automatically.

Project defaults can be placed in `<project-dir>/compositor.json`; the checked
in [`examples/compositor.json`](../examples/compositor.json) shows the supported
keys. CLI options override matching project values.

## Layout and persistence

```text
<project-dir>/
  scene_manifest.json
  scenes/<scene-id>/frames/frame_000000.png
  output/final.mp4
```

The manifest order determines video order. Each scene's actual frame rate is
taken from its render document, then scene entry, then project manifest. Frames
must start at zero and form one contiguous sequence. Every PNG in a scene must
have the same dimensions, and those dimensions must agree with its render
document. Output dimensions can be requested; FFmpeg scales with Lanczos.
Frame count / FPS determines clip duration; when storyboard duration is
present it is checked against that count within one frame.

The `compositions` table stores job ID, input paths and SHA-256 hashes,
configuration, status, timestamps, output metadata and errors. Composition
failure does not rerender scenes. `compose --resume` reuses a completed output
only when its input fingerprint and output hash still match; changed frames or
settings trigger a new encode. Interrupted running jobs recover as pending.

## Audio and transitions

The Python interface supports optional narration and music inputs, independent
volume levels, audio fades, and looping music. The final audio is padded or
trimmed to the video timeline so short audio cannot shorten the video.
Background music is generated with the built-in procedural synthesizer or
imported from a local file; it is not AI-generated.

Hard cuts are the default. Fade applies deterministic fade-in/out to each
scene. Crossfade uses FFmpeg `xfade`; overlap time is compensated at the end so
the intended total timeline duration is retained. Transition choice is global
for now; per-boundary transition fields are reserved by the manifest but are
not currently interpreted. Bad frame numbering is an error.

## Troubleshooting

- **FFmpeg not found:** install with `brew install ffmpeg` and verify `ffmpeg`
  and `ffprobe` are on `PATH`.
- **No libx264:** install an FFmpeg build that includes the `libx264` encoder.
- **Missing frames or gaps:** rerun `aevora render <project-id>`; frame
  ranges that do not cover zero through the complete scene cannot be composed.
- **Duration / resolution validation:** confirm scene frame count, render FPS,
  and render document resolution agree. Output is checked with ffprobe.
- **Output validation failure:** inspect `aevora events <project-id>` and
  `aevora status <project-id>`, then retry `aevora compose --resume`.

Known limitations: local FFmpeg is required; per-scene transition settings and
advanced audio ducking are not implemented.
