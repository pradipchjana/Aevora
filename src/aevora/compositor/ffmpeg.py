"""FFmpeg process adapter; all invocations use argument arrays."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path


class FFmpeg:
    def __init__(self, executable: str = "ffmpeg"):
        self.executable = shutil.which(executable) if "/" not in executable else executable

    def check(self) -> str:
        if not self.executable or not Path(self.executable).is_file():
            raise RuntimeError(
                "FFmpeg was not found. Install it (macOS: brew install ffmpeg) and retry."
            )
        result = subprocess.run(
            [self.executable, "-version"], check=False, capture_output=True, text=True
        )
        if result.returncode:
            raise RuntimeError(f"FFmpeg version check failed: {result.stderr.strip()}")
        encoders = subprocess.run(
            [self.executable, "-hide_banner", "-encoders"],
            check=False,
            capture_output=True,
            text=True,
        )
        if encoders.returncode or "libx264" not in encoders.stdout:
            raise RuntimeError(
                "This FFmpeg build does not provide libx264; install an FFmpeg build with H.264 encoding support."
            )
        return result.stdout.splitlines()[0]

    def run(self, args: list[str]) -> None:
        result = subprocess.run(
            [self.executable, *args], check=False, capture_output=True, text=True
        )
        if result.returncode:
            detail = result.stderr.strip().splitlines()[-12:]
            raise RuntimeError("FFmpeg failed:\n" + "\n".join(detail))

    def check_filter(self, name: str) -> None:
        if not self.executable or not Path(self.executable).is_file():
            raise RuntimeError("FFmpeg is required to burn subtitles into the output video.")
        result = subprocess.run(
            [self.executable, "-hide_banner", "-filters"],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            raise RuntimeError(f"Could not inspect FFmpeg filters: {result.stderr.strip()}")
        if not any(line.split()[1:2] == [name] for line in result.stdout.splitlines()):
            raise RuntimeError(
                f"FFmpeg filter '{name}' is unavailable; install an FFmpeg build with libass."
            )

    def measure_loudness(
        self,
        path: Path,
        integrated_target: float = -16.0,
        true_peak_target: float = -1.5,
        loudness_range: float = 11.0,
    ) -> dict[str, float]:
        if not self.executable or not Path(self.executable).is_file():
            raise RuntimeError("FFmpeg is required for loudness measurement.")
        result = subprocess.run(
            [
                self.executable,
                "-hide_banner",
                "-nostats",
                "-i",
                str(path),
                "-af",
                (
                    f"loudnorm=I={integrated_target}:TP={true_peak_target}:"
                    f"LRA={loudness_range}:print_format=json"
                ),
                "-f",
                "null",
                "-",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        match = re.search(r'\{\s*"input_i".*?\}', result.stderr, re.DOTALL)
        if result.returncode or not match:
            raise RuntimeError(
                f"FFmpeg loudness measurement failed: {result.stderr.strip().splitlines()[-8:]}"
            )
        try:
            values = json.loads(match.group())
            return {
                "integrated_lufs": float(values["input_i"]),
                "true_peak_dbtp": float(values["input_tp"]),
                "loudness_range_lu": float(values["input_lra"]),
            }
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError(f"FFmpeg returned invalid loudness measurements: {exc}") from exc

    def probe(self, path: Path) -> dict:
        executable = shutil.which("ffprobe")
        if not executable:
            raise RuntimeError(
                "ffprobe was not found; install it alongside FFmpeg to validate MP4 output."
            )
        result = subprocess.run(
            [
                executable,
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,width,height,r_frame_rate,codec_name,pix_fmt",
                "-of",
                "json",
                str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            raise RuntimeError(f"MP4 validation failed: {result.stderr.strip()}")
        try:
            data = json.loads(result.stdout)
            video = next(s for s in data["streams"] if s["codec_type"] == "video")
            duration = float(data["format"]["duration"])
            return {
                "duration": duration,
                "fps": video["r_frame_rate"],
                "resolution": [video["width"], video["height"]],
                "codec": video["codec_name"],
                "pixel_format": video["pix_fmt"],
            }
        except (ValueError, KeyError, StopIteration) as exc:
            raise RuntimeError(
                f"MP4 validation did not find a playable video stream: {exc}"
            ) from exc
