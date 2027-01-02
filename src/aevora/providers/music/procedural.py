from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

from aevora.providers.base import MediaResult, ProviderCapabilities
from aevora.providers.music.base import MusicRequest

_SAMPLE_RATE = 24000
_CHORD_SECONDS = 4.0
_MAJOR_PROGRESSIONS = ((0, 7, 9, 5), (0, 5, 3, 7), (0, 9, 5, 7))
_MINOR_PROGRESSIONS = ((0, 8, 3, 10), (0, 5, 8, 3), (0, 10, 5, 8))
_MAJOR_SCALE = (0, 2, 4, 7, 9, 12, 14, 16, 19)
_MINOR_SCALE = (0, 3, 5, 7, 10, 12, 15, 17, 19)


class ProceduralMusicProvider:
    """Create a gentle, deterministic ambient backing track with local synthesis."""

    provider_id = "procedural"
    model = "aevora-synth-v1"
    capabilities = ProviderCapabilities(
        modality="music",
        local=True,
        generation=True,
        options=("prompt", "duration", "mood", "genre", "intensity", "seed"),
    )

    def check(self) -> dict:
        return {"available": True, "reason": "Built-in procedural audio synthesis is ready"}

    def generate(self, request: MusicRequest, output_path: str) -> MediaResult:
        if request.output_format.lower() not in {"wav", "wave"}:
            raise ValueError("Procedural music currently supports WAV output only")
        if request.duration_seconds > 3600:
            raise ValueError("Procedural music duration cannot exceed one hour")

        description = " ".join(
            value.lower()
            for value in (request.prompt, request.mood or "", request.genre or "")
        )
        minor = any(word in description for word in ("sad", "dark", "mystery", "minor", "tense"))
        progression = _MINOR_PROGRESSIONS if minor else _MAJOR_PROGRESSIONS
        scale = _MINOR_SCALE if minor else _MAJOR_SCALE
        seed = request.seed if request.seed is not None else 0
        randomizer = random.Random(seed)
        chords = progression[seed % len(progression)]
        melody = [randomizer.choice(scale) for _ in range(32)]
        intensity = request.intensity if request.intensity is not None else 0.35
        level = 0.25 + intensity * 0.35
        total_samples = round(request.duration_seconds * _SAMPLE_RATE)
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)

        with wave.open(str(output), "wb") as audio:
            audio.setnchannels(2)
            audio.setsampwidth(2)
            audio.setframerate(_SAMPLE_RATE)
            for chunk_start in range(0, total_samples, 2048):
                chunk_end = min(chunk_start + 2048, total_samples)
                frames = bytearray()
                for sample_index in range(chunk_start, chunk_end):
                    seconds = sample_index / _SAMPLE_RATE
                    chord_index = int(seconds / _CHORD_SECONDS) % len(chords)
                    chord_offset = chords[chord_index]
                    chord_time = seconds % _CHORD_SECONDS
                    chord_envelope = min(1.0, chord_time / 0.8, (_CHORD_SECONDS - chord_time) / 0.8)
                    sample = 0.0
                    for interval in (0, 4 if not minor else 3, 7):
                        frequency = 130.81 * 2 ** ((chord_offset + interval) / 12)
                        sample += (
                            math.sin(2 * math.pi * frequency * seconds)
                            + 0.22 * math.sin(4 * math.pi * frequency * seconds)
                        ) * 0.09

                    beat_index = int(seconds / 0.6)
                    beat_start = beat_index * 0.6
                    beat_age = seconds - beat_start
                    note = melody[beat_index % len(melody)]
                    melody_frequency = 261.63 * 2 ** ((chord_offset + note) / 12)
                    if beat_age < 0.5:
                        sample += (
                            math.sin(2 * math.pi * melody_frequency * beat_age)
                            + 0.15 * math.sin(4 * math.pi * melody_frequency * beat_age)
                        ) * math.exp(-beat_age * 5) * 0.16

                    bass_frequency = 65.41 * 2 ** (chord_offset / 12)
                    bass_age = seconds % 2.0
                    sample += math.sin(2 * math.pi * bass_frequency * seconds) * (
                        math.exp(-bass_age * 1.8) * 0.08
                    )

                    edge_fade = min(1.0, seconds / 1.5, (total_samples / _SAMPLE_RATE - seconds) / 1.5)
                    value = max(-0.95, min(0.95, sample * chord_envelope * level * edge_fade))
                    left = round(value * 32767)
                    right = round(
                        max(-0.95, min(0.95, value + math.sin(seconds * 0.35) * 0.002)) * 32767
                    )
                    frames.extend(struct.pack("<hh", left, right))
                audio.writeframesraw(frames)

        return MediaResult(
            path=str(output),
            mime_type="audio/wav",
            duration_seconds=total_samples / _SAMPLE_RATE,
            metadata={
                "sample_rate": _SAMPLE_RATE,
                "channels": 2,
                "synthesis": "procedural-ambient",
                "mood": "minor" if minor else "major",
                "seed": seed,
            },
        )
