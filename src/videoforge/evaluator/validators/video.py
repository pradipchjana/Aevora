from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from videoforge.evaluator.models import Check


def validate_video(
    path: Path,
    *,
    expected_resolution: tuple[int, int] | None = None,
    expected_fps: int | None = None,
    expected_duration: float | None = None,
    expect_audio: bool | None = None,
) -> tuple[list[Check], dict]:
    probe = shutil.which("ffprobe")
    if not path.is_file() or path.stat().st_size == 0:
        return [
            Check(
                "video.exists",
                False,
                "critical",
                "Video file is missing or empty",
                {"path": str(path)},
                category="composition_issue",
                repair_action="recompose",
                automatic=True,
            )
        ], {}
    if not probe:
        return [
            Check(
                "video.probe_available",
                False,
                "critical",
                "ffprobe is unavailable; install FFmpeg to validate the video",
                {"path": str(path)},
                category="infrastructure_error",
            )
        ], {}
    command = [
        probe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,duration,width,height,r_frame_rate,codec_name",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        return [
            Check(
                "video.valid",
                False,
                "critical",
                result.stderr.strip() or "ffprobe failed",
                {"path": str(path)},
                category="composition_issue",
                repair_action="recompose",
                automatic=True,
            )
        ], {}
    try:
        data = json.loads(result.stdout)
        streams = data.get("streams", [])
        video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
        audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
        if not video:
            raise ValueError("No video stream found")
        duration = float(data["format"]["duration"])
        checks = [
            Check(
                "video.valid",
                True,
                evidence={
                    "path": str(path),
                    "duration": duration,
                    "codec": video.get("codec_name"),
                },
            )
        ]
        if expected_resolution:
            actual = (int(video["width"]), int(video["height"]))
            passed = actual == expected_resolution
            checks.append(
                Check(
                    "video.resolution",
                    passed,
                    "high" if not passed else "none",
                    f"Video resolution is {actual}, expected {expected_resolution}"
                    if not passed
                    else None,
                    {"actual": actual, "expected": expected_resolution},
                    category="composition_issue",
                    repair_action="recompose",
                    automatic=True,
                )
            )
        if expected_fps:
            actual_fps = float(Fraction(video["r_frame_rate"]))
            passed = abs(actual_fps - expected_fps) <= 0.01
            checks.append(
                Check(
                    "video.fps",
                    passed,
                    "high" if not passed else "none",
                    f"Video FPS is {actual_fps}, expected {expected_fps}" if not passed else None,
                    {"actual": actual_fps, "expected": expected_fps},
                    category="composition_issue",
                    repair_action="recompose",
                    automatic=True,
                )
            )
        if expected_duration is not None:
            passed = abs(duration - expected_duration) <= max(1 / (expected_fps or 30), 0.05)
            checks.append(
                Check(
                    "video.duration",
                    passed,
                    "high" if not passed else "none",
                    f"Video duration is {duration:.3f}s, expected {expected_duration:.3f}s"
                    if not passed
                    else None,
                    {"actual": duration, "expected": expected_duration},
                    category="composition_issue",
                    repair_action="recompose",
                    automatic=True,
                )
            )
        if expect_audio is not None:
            passed = (audio is not None) == expect_audio
            checks.append(
                Check(
                    "video.audio_stream",
                    passed,
                    "medium" if not passed else "none",
                    "Audio stream presence does not match composition inputs"
                    if not passed
                    else None,
                    {"expected": expect_audio, "present": audio is not None},
                    category="audio_issue",
                    repair_action="recompose",
                    automatic=True,
                )
            )
        if audio and audio.get("duration"):
            audio_duration = float(audio["duration"])
            synchronized = abs(audio_duration - duration) <= 0.25
            checks.append(
                Check(
                    "video.audio_sync",
                    synchronized,
                    "medium" if not synchronized else "none",
                    "Audio and video stream durations differ" if not synchronized else None,
                    {"audio_duration": audio_duration, "video_duration": duration},
                    category="audio_issue",
                    repair_action="recompose",
                    automatic=True,
                )
            )
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            black = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-i",
                    str(path),
                    "-vf",
                    "blackdetect=d=0.5:pix_th=0.10",
                    "-an",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            intervals = re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", black.stderr)
            checks.append(
                Check(
                    "video.black_sections",
                    not intervals,
                    "high" if intervals else "none",
                    "Final video contains detected black sections" if intervals else None,
                    {"intervals": intervals},
                    category="composition_issue",
                    repair_action="recompose",
                    automatic=True,
                )
            )
        return checks, {
            "duration": duration,
            "resolution": [video.get("width"), video.get("height")],
            "fps": video.get("r_frame_rate"),
            "video_codec": video.get("codec_name"),
            "audio_present": audio is not None,
        }
    except (ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError) as exc:
        return [
            Check(
                "video.valid",
                False,
                "critical",
                str(exc),
                {"path": str(path)},
                category="composition_issue",
                repair_action="recompose",
                automatic=True,
            )
        ], {}
