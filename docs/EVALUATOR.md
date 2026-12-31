# Autonomous evaluator (v0.6)

The evaluator reuses the project runtime and current renderer, asset manager,
narration adapter, and compositor. It does not restart the complete pipeline.
Results are cached by hashes of the manifest, selected frames, relevant assets,
video, and evaluation policy. Changing an input or policy causes a new run.

## Checks

| Area | Deterministic checks |
| --- | --- |
| Manifest | Existing file, Pydantic schema, positive duration, camera planes, objects, explicit lights, referenced files |
| Frames | Numbered contiguous PNG files, CRC/decoding, dimensions, expected count, nearly black frames |
| Assets | Asset file existence, recorded size/hash, supported image/audio media integrity |
| Audio | WAV integrity, sample rate, silence, clipping, project narration duration alignment, final integrated LUFS and true peak |
| Video | MP4 existence, ffprobe video/audio/subtitle streams, resolution, FPS, duration and A/V duration; optional FFmpeg black-section detection |

The evaluator does not infer object presence with image processing. The optional
vision adapter samples the middle frame and asks an Ollama vision model to
compare it with the scene description. It first checks `/api/show` for the
`vision` capability. This adapter is optional and has not been tested with an
installed vision model in this environment. Its findings are evidence only and
are not automatically repaired.

## Scores and status

Checks have `none`, `low`, `medium`, `high`, or `critical` severity. Failed
checks deduct 0, 5, 15, 30, or 60 points respectively. The score is clamped to
0–100. A critical failure always sets `failed`, regardless of the score.
Otherwise a score below `pass_threshold` is `needs_repair`; noncritical failed
checks produce `warning`; all checks passing produces `pass`.

Default policy is in `EvaluationPolicy` in
`src/aevora/evaluator/policies.py`. Project-specific overrides may be
written to `<project-dir>/evaluation.json`, for example:

```json
{
  "pass_threshold": 90,
  "max_repair_attempts": 3,
  "per_scene_attempts": 1,
  "black_luminance_threshold": 12,
  "black_pixel_fraction": 0.98,
  "audio_loudness_target_lufs": -16,
  "audio_loudness_tolerance_lu": 2,
  "audio_true_peak_limit_dbtp": -1
}
```

## Failure classification and repair policy

Failures carry stable IDs, category, severity, scene/asset identity, evidence,
and a proposed action. Supported automatic actions are:

- `rerender_scene`: rerender only the scene with damaged or missing frames.
- `regenerate_narration`: request narration for the affected scene through the
  configured existing provider.
- `recompose`: rebuild the final MP4 from validated rendered frames.

Manifest edits, image/music regeneration, and unavailable provider repairs are
reported as manual/blocked. A compositor error does not rerender scenes. Prior
outputs are not deleted. Every completed action triggers evaluation again.
Attempt limits stop repetitive repairs. A provider/configuration error should
be fixed before retrying; it is not treated as a transient generation loop.

## CLI

```bash
aevora evaluate <project-id>
aevora evaluate <project-id> --scene scene_001
aevora evaluate <project-id> --assets
aevora evaluate <project-id> --video
aevora evaluate <project-id> --vision-model <installed-vision-model>
aevora repair <project-id> [--scene scene_001] [--resume]
aevora quality-report <project-id>
aevora status <project-id>
```

`evaluate --assets` evaluates indexed assets only. `--video` includes video
checks; ffprobe is required and FFmpeg black detection and EBU R128 loudness
measurement run when available. Loudness targets are configurable in
`evaluation.json`.
Evaluation and repair history is visible in `status` and in the SQLite runtime.
`repair --resume` retries interrupted pending repair actions. A nonzero CLI
result signals unresolved failed/needs-repair quality.

## Example report

See [`examples/evaluation-report.json`](../examples/evaluation-report.json).

## Troubleshooting and limitations

- Install `ffmpeg` (which provides `ffprobe`) for video checks and composition;
  macOS: `brew install ffmpeg`.
- A missing scene frame is repaired by scene rerender. Ensure the Node renderer
  dependencies and Chromium are installed (`docs/RENDERING.md`).
- Narration repair requires the configured local speech provider to be
  available. The evaluator does not silently switch providers.
- Asset-level silence and clipping analysis currently supports WAV. The final
  MP4 audio stream is measured using FFmpeg's `loudnorm` filter.
- Black-frame checks use average decoded pixel luminance, so intentionally dark
  shots may be flagged. Adjust policy or review the finding.
- Cross-scene visual consistency, object detection, and autonomous manifest
  editing are not implemented. VLM quality depends on a genuinely vision-capable
  local model and is not claimed as available until checked.
- MP4 stream inspection and audio loudness measurement require FFprobe/FFmpeg.
