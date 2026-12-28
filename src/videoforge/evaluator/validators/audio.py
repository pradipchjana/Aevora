from __future__ import annotations

import wave
from pathlib import Path

from videoforge.evaluator.models import Check


def inspect_audio(path: Path, policy, expected_duration: float | None = None) -> list[Check]:
    try:
        with wave.open(str(path), "rb") as audio:
            rate, frames, channels, width = (
                audio.getframerate(),
                audio.getnframes(),
                audio.getnchannels(),
                audio.getsampwidth(),
            )
            duration = frames / rate
            data = audio.readframes(frames)
        if rate < 8000 or rate > 96000:
            return [
                Check(
                    "audio.sample_rate",
                    False,
                    "high",
                    "Unsupported sample rate",
                    {"sample_rate": rate},
                    category="audio_issue",
                )
            ]
        if width not in {1, 2, 3, 4} or channels < 1:
            raise ValueError("Unsupported PCM layout")
        silence_bytes = 0
        clipped = 0
        sample_count = 0
        for index in range(0, len(data) - width + 1, width):
            if width == 1:
                value = data[index] - 128
                maximum = 127
            else:
                value = int.from_bytes(data[index : index + width], "little", signed=True)
                maximum = (1 << (width * 8 - 1)) - 1
            sample_count += 1
            silence_bytes += abs(value) <= policy.audio_silence_rms
            clipped += abs(value) >= int(maximum * 0.999)
        silence_fraction = silence_bytes / sample_count if sample_count else 1.0
        checks = [
            Check(
                "audio.integrity",
                duration > 0,
                "critical" if duration <= 0 else "none",
                "Audio duration is zero" if duration <= 0 else None,
                {
                    "path": str(path),
                    "duration": duration,
                    "sample_rate": rate,
                    "channels": channels,
                    "sample_width": width,
                },
                category="audio_issue",
            ),
            Check(
                "audio.silence",
                silence_fraction < policy.maximum_silence_fraction,
                "high" if silence_fraction >= policy.maximum_silence_fraction else "none",
                "Audio is unexpectedly silent"
                if silence_fraction >= policy.maximum_silence_fraction
                else None,
                {"silent_sample_fraction": silence_fraction},
                category="audio_issue",
            ),
            Check(
                "audio.clipping",
                clipped / sample_count < 0.01 if sample_count else True,
                "medium" if sample_count and clipped / sample_count >= 0.01 else "none",
                "Audio has frequent clipped samples"
                if sample_count and clipped / sample_count >= 0.01
                else None,
                {"clipped_sample_fraction": clipped / sample_count if sample_count else 0},
                category="audio_issue",
            ),
        ]
        if expected_duration is not None:
            mismatch = abs(duration - expected_duration) > max(0.5, expected_duration * 0.05)
            checks.append(
                Check(
                    "audio.duration_alignment",
                    not mismatch,
                    "medium" if mismatch else "none",
                    "Audio duration differs from the expected video duration" if mismatch else None,
                    {"audio_duration": duration, "expected_duration": expected_duration},
                    category="audio_issue",
                )
            )
        return checks
    except (OSError, wave.Error, ValueError) as exc:
        return [
            Check(
                "audio.integrity",
                False,
                "critical",
                str(exc),
                {"path": str(path)},
                category="corrupt_asset",
                repair_action="regenerate_asset",
                automatic=True,
            )
        ]
