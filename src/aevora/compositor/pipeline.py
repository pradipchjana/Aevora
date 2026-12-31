"""Deterministic timeline validation and FFmpeg composition."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from aevora.compositor.ffmpeg import FFmpeg


@dataclass(frozen=True)
class SoundEffectCue:
    path: str
    start: float
    volume: float = 1.0
    duration: float | None = None


@dataclass(frozen=True)
class ComposeConfig:
    fps: int | None = None
    width: int | None = None
    height: int | None = None
    crf: int = 20
    preset: str = "medium"
    transition: str | None = None
    transition_duration: float = 0.5
    narration: str | None = None
    music: str | None = None
    narration_volume: float = 1.0
    music_volume: float = 0.2
    audio_fade_in: float = 0.0
    audio_fade_out: float = 0.0
    loop_music: bool = True
    sound_effects: tuple[SoundEffectCue, ...] = ()
    duck_music: bool = True
    loudness_target_lufs: float | None = -16.0
    true_peak_db: float = -1.5
    loudness_range: float = 11.0
    subtitles: str | None = None
    subtitle_mode: str = "track"

    def __post_init__(self):
        object.__setattr__(
            self,
            "sound_effects",
            tuple(
                cue if isinstance(cue, SoundEffectCue) else SoundEffectCue(**cue)
                for cue in self.sound_effects
            ),
        )


def png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as f:
        header = f.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        raise ValueError(f"Frame is not a valid PNG: {path}")
    width, height = struct.unpack(">II", header[16:24])
    if not width or not height:
        raise ValueError(f"Invalid PNG dimensions: {path}")
    return width, height


def scene_timeline(project_dir: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    scenes = manifest.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Scene manifest must contain a non-empty scenes list")
    timeline, cursor = [], 0.0
    for item in scenes:
        sid = item.get("id") or item.get("sceneId")
        if not sid:
            raise ValueError("Each scene requires an id")
        directory = project_dir / "scenes" / sid / "frames"
        if not directory.is_dir():
            raise FileNotFoundError(f"Frame directory missing for scene {sid}: {directory}")
        unsupported = [
            path.name
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".webp", ".bmp"}
        ]
        if unsupported:
            raise ValueError(f"Unsupported frame format in scene {sid}: {unsupported}")
        paths = sorted(directory.glob("*.png"))
        if not paths:
            raise FileNotFoundError(f"No PNG frames found for scene {sid}: {directory}")
        # Renderer uses frame_000000.png; accept only a single contiguous sequence.
        indexed = {}
        for path in paths:
            import re

            match = re.fullmatch(r"frame_(\d+)\.png", path.name)
            if not match:
                raise ValueError(f"Unexpected frame filename in {sid}: {path.name}")
            index = int(match.group(1))
            if index in indexed:
                raise ValueError(f"Duplicate frame index {index} in scene {sid}")
            indexed[index] = path
        indices = sorted(indexed)
        if indices != list(range(indices[0], indices[-1] + 1)):
            raise ValueError(f"Missing frame in scene {sid}: found indices {indices}")
        if indices[0] != 0:
            raise ValueError(f"Scene {sid} frame sequence must start at 0, found {indices[0]}")
        fps = int(
            (item.get("render") or {}).get("fps") or item.get("fps") or manifest.get("fps") or 30
        )
        if fps < 1:
            raise ValueError(f"Invalid FPS for scene {sid}: {fps}")
        render_doc = item.get("render") or {}
        resolution = render_doc.get("resolution", item.get("resolution", {}))
        dims = [png_dimensions(indexed[i]) for i in indices]
        if len(set(dims)) != 1:
            raise ValueError(f"Frame resolution mismatch within scene {sid}: {sorted(set(dims))}")
        declared = (resolution.get("width"), resolution.get("height")) if resolution else None
        if declared and None not in declared and dims[0] != declared:
            raise ValueError(
                f"Frame resolution for {sid} is {dims[0]}, manifest declares {declared}"
            )
        count = len(indices)
        duration = count / fps
        declared_position = item.get("timeline_position", item.get("position"))
        if declared_position is not None and abs(float(declared_position) - cursor) > 1e-6:
            raise ValueError(
                f"Scene {sid} timeline position {declared_position} does not follow the previous scene ending at {cursor:.6f}s"
            )
        if (
            item.get("duration_seconds")
            and abs(float(item["duration_seconds"]) - duration) > 1 / fps + 1e-6
        ):
            raise ValueError(
                f"Scene {sid} has {count} frames at {fps} FPS ({duration:.3f}s), inconsistent with duration_seconds"
            )
        timeline.append(
            {
                "scene_id": sid,
                "frames": [indexed[i] for i in indices],
                "fps": fps,
                "frame_count": count,
                "duration": duration,
                "position": cursor,
                "resolution": dims[0],
                "transition": item.get("transition") or render_doc.get("transition", "cut"),
            }
        )
        cursor += duration
    return timeline


class Compositor:
    def __init__(self, ffmpeg: FFmpeg | None = None):
        self.ffmpeg = ffmpeg or FFmpeg()

    def compose(
        self, timeline: list[dict[str, Any]], output: Path, config: ComposeConfig
    ) -> dict[str, Any]:
        if not timeline:
            raise ValueError("Cannot compose an empty timeline")
        if not 0 <= config.crf <= 51:
            raise ValueError("CRF must be between 0 and 51")
        if any(not 0 <= value <= 10 for value in (config.narration_volume, config.music_volume)):
            raise ValueError("Audio volume levels must be between 0 and 10")
        if min(config.audio_fade_in, config.audio_fade_out, config.transition_duration) < 0:
            raise ValueError("Fade and transition durations cannot be negative")
        duration_total = sum(scene["duration"] for scene in timeline)
        if config.audio_fade_in > duration_total or config.audio_fade_out > duration_total:
            raise ValueError("Audio fade duration cannot exceed the video duration")
        if config.transition not in (None, "cut", "fade", "crossfade"):
            raise ValueError("Transition must be cut, fade or crossfade")
        if config.loudness_target_lufs is not None and not -36 <= config.loudness_target_lufs <= -5:
            raise ValueError("Loudness target must be between -36 and -5 LUFS")
        if not -9 <= config.true_peak_db <= 0:
            raise ValueError("True-peak target must be between -9 and 0 dBTP")
        if not 1 <= config.loudness_range <= 20:
            raise ValueError("Loudness range must be between 1 and 20 LU")
        if config.subtitle_mode not in {"track", "burn"}:
            raise ValueError("Subtitle mode must be 'track' or 'burn'")
        self.ffmpeg.check()
        fps = config.fps or timeline[0]["fps"]
        width = config.width or timeline[0]["resolution"][0]
        height = config.height or timeline[0]["resolution"][1]
        if config.width is None and config.height is None:
            expected = timeline[0]["resolution"]
            mismatches = [s["scene_id"] for s in timeline if s["resolution"] != expected]
            if mismatches:
                raise ValueError(
                    f"Scene resolution mismatch; expected {expected}, differing scenes: {mismatches}. "
                    "Set output width and height to scale explicitly."
                )
        if fps < 1 or width < 1 or height < 1:
            raise ValueError("Output FPS and dimensions must be positive")
        output.parent.mkdir(parents=True, exist_ok=True)
        args = ["-y"]
        for scene in timeline:
            # Explicit image list avoids filename pattern gaps and respects manifest order.
            args += [
                "-framerate",
                str(scene["fps"]),
                "-i",
                str(scene["frames"][0].parent / "frame_%06d.png"),
            ]
        audio_inputs: list[tuple[str, str, bool, SoundEffectCue | None]] = []
        for name, path, loop in (
            ("narration", config.narration, False),
            ("music", config.music, config.loop_music),
        ):
            if path:
                if not Path(path).is_file():
                    raise FileNotFoundError(f"Audio file not found: {path}")
                if loop:
                    args += ["-stream_loop", "-1"]
                args += ["-i", path]
                audio_inputs.append((name, path, loop, None))
        for cue in config.sound_effects:
            if not Path(cue.path).is_file():
                raise FileNotFoundError(f"Sound-effect file not found: {cue.path}")
            if cue.start >= duration_total:
                raise ValueError(f"Sound-effect start time exceeds video duration: {cue.start}")
            if cue.start < 0 or not 0 <= cue.volume <= 10:
                raise ValueError("Sound-effect start and volume are out of range")
            if cue.duration is not None and cue.duration <= 0:
                raise ValueError("Sound-effect duration must be positive")
            args += ["-i", cue.path]
            audio_inputs.append(("sound_effect", cue.path, False, cue))
        subtitle_input = None
        subtitle_path = None
        if config.subtitles:
            subtitle_path = Path(config.subtitles)
            if not subtitle_path.is_file():
                raise FileNotFoundError(f"Subtitle file not found: {subtitle_path}")
            if config.subtitle_mode == "burn":
                self.ffmpeg.check_filter("subtitles")
            else:
                subtitle_input = len(timeline) + len(audio_inputs)
                args += ["-i", str(subtitle_path)]
        filters = []
        trans = config.transition or next(
            (scene["transition"] for scene in timeline[1:] if scene["transition"] != "cut"),
            "cut",
        )
        if trans == "dissolve":
            trans = "crossfade"
        if trans not in {"cut", "fade", "crossfade"}:
            raise ValueError(f"Unsupported scene transition: {trans}")
        for i, scene in enumerate(timeline):
            filters.append(
                f"[{i}:v]scale={width}:{height}:flags=lanczos,fps={fps},setsar=1,format=yuv420p[v{i}]"
            )
        if trans == "crossfade" and len(timeline) > 1:
            # xfade overlaps are compensated by extending the final stream; total duration stays the sum.
            duration = min(config.transition_duration, *(s["duration"] / 2 for s in timeline))
            current = "v0"
            offset = timeline[0]["duration"] - duration
            for i in range(1, len(timeline)):
                dest = f"x{i}"
                filters.append(
                    f"[{current}][v{i}]xfade=transition=fade:duration={duration}:offset={offset}[{dest}]"
                )
                current = dest
                offset += timeline[i]["duration"] - duration
            total = sum(s["duration"] for s in timeline)
            filters.append(
                f"[{current}]tpad=stop_mode=clone:stop_duration={duration * (len(timeline) - 1)},trim=duration={total},setpts=PTS-STARTPTS[outv]"
            )
        else:
            if trans == "fade":
                for i, scene in enumerate(timeline):
                    d = min(config.transition_duration, scene["duration"] / 2)
                    filters.append(
                        f"[v{i}]fade=t=in:st=0:d={d},fade=t=out:st={max(0, scene['duration'] - d)}:d={d}[f{i}]"
                    )
                names = [f"f{i}" for i in range(len(timeline))]
            else:
                names = [f"v{i}" for i in range(len(timeline))]
            joins = "".join(f"[{name}]" for name in names)
            filters.append(f"{joins}concat=n={len(names)}:v=1:a=0[outv]")
        output_label = "[outv]"
        if config.subtitles and config.subtitle_mode == "burn":
            escaped_path = (
                str(subtitle_path.resolve())
                .replace("\\", "\\\\")
                .replace(":", "\\:")
                .replace("'", "\\'")
                .replace(",", "\\,")
                .replace(";", "\\;")
                .replace("[", "\\[")
                .replace("]", "\\]")
            )
            filters.append(
                f"{output_label}subtitles=filename='{escaped_path}':"
                "force_style='FontName=Arial,FontSize=18,PrimaryColour=&H00FFFFFF,"
                "OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,MarginV=120'"
                "[captioned]"
            )
            output_label = "[captioned]"
        if audio_inputs:
            tracks: dict[str, str] = {}
            for index, (name, _path, _loop, cue) in enumerate(audio_inputs, start=len(timeline)):
                label = (
                    f"fx{index - len(timeline)}"
                    if name == "sound_effect"
                    else f"a{index - len(timeline)}"
                )
                if name == "narration":
                    filters.append(
                        f"[{index}:a]volume={config.narration_volume},"
                        f"atrim=duration={duration_total},asetpts=PTS-STARTPTS[{label}]"
                    )
                elif name == "music":
                    filters.append(
                        f"[{index}:a]volume={config.music_volume},"
                        f"atrim=duration={duration_total},asetpts=PTS-STARTPTS[{label}]"
                    )
                else:
                    assert cue is not None
                    trim = f",atrim=duration={cue.duration}" if cue.duration else ""
                    delay_ms = round(cue.start * 1000)
                    filters.append(
                        f"[{index}:a]volume={cue.volume}{trim},"
                        f"adelay={delay_ms}:all=1,apad=whole_dur={duration_total},"
                        f"atrim=duration={duration_total},asetpts=PTS-STARTPTS[{label}]"
                    )
                tracks[name + str(index)] = label
            narration_track = next(
                (label for name, label in tracks.items() if name.startswith("narration")), None
            )
            music_track = next(
                (label for name, label in tracks.items() if name.startswith("music")), None
            )
            if narration_track and music_track and config.duck_music:
                filters.append(f"[{narration_track}]asplit=2[voice_mix][voice_sidechain]")
                filters.append(
                    f"[{music_track}][voice_sidechain]"
                    "sidechaincompress=threshold=0.03:ratio=8:attack=20:release=350[ducked_music]"
                )
                tracks = {
                    key: (
                        "ducked_music"
                        if label == music_track
                        else "voice_mix"
                        if label == narration_track
                        else label
                    )
                    for key, label in tracks.items()
                }
            labels = list(tracks.values())
            audio_chain = (
                f"{''.join(f'[{label}]' for label in labels)}"
                f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
                f"apad,atrim=duration={duration_total}"
            )
            if config.audio_fade_in > 0:
                audio_chain += f",afade=t=in:st=0:d={config.audio_fade_in}"
            if config.audio_fade_out > 0:
                audio_chain += f",afade=t=out:st={max(0, duration_total - config.audio_fade_out)}:d={config.audio_fade_out}"
            if config.loudness_target_lufs is not None:
                audio_chain += (
                    f",loudnorm=I={config.loudness_target_lufs}:TP={config.true_peak_db}:"
                    f"LRA={config.loudness_range}:print_format=summary"
                )
            filters.append(f"{audio_chain}[outa]")
            args += ["-filter_complex", ";".join(filters), "-map", output_label, "-map", "[outa]"]
            args += ["-c:a", "aac", "-b:a", "192k"]
        else:
            args += ["-filter_complex", ";".join(filters), "-map", output_label, "-an"]
        if subtitle_input is not None:
            args += ["-map", f"{subtitle_input}:s:0", "-c:s", "mov_text"]
        args += [
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            config.preset,
            "-crf",
            str(config.crf),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output),
        ]
        self.ffmpeg.run(args)
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("FFmpeg returned without producing a non-empty output file")
        probed = self.ffmpeg.probe(output)
        expected_duration = sum(s["duration"] for s in timeline)
        if abs(probed["duration"] - expected_duration) > 1 / fps + 0.05:
            raise RuntimeError(
                f"Encoded duration {probed['duration']:.3f}s differs from timeline {expected_duration:.3f}s"
            )
        if probed["resolution"] != [width, height]:
            raise RuntimeError(
                f"Encoded resolution {probed['resolution']} differs from requested {[width, height]}"
            )
        try:
            encoded_fps = float(Fraction(probed["fps"]))
        except (TypeError, ValueError, ZeroDivisionError) as exc:
            raise RuntimeError(f"Could not validate encoded frame rate: {probed['fps']}") from exc
        if abs(encoded_fps - fps) > 0.01:
            raise RuntimeError(f"Encoded FPS {probed['fps']} differs from requested {fps}")
        if probed.get("codec") not in (None, "h264") or probed.get("pixel_format") not in (
            None,
            "yuv420p",
        ):
            raise RuntimeError("Output must contain H.264 video in yuv420p format")
        loudness = None
        if audio_inputs:
            loudness = self.ffmpeg.measure_loudness(
                output,
                config.loudness_target_lufs or -16.0,
                config.true_peak_db,
                config.loudness_range,
            )
        return {
            "duration": probed["duration"],
            "fps": fps,
            "resolution": [width, height],
            "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "loudness": loudness,
        }
