"""macOS built-in speech synthesis adapter using `say` and `afconvert`."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from videoforge.providers.base import MediaResult, ProviderCapabilities
from videoforge.providers.tts.base import TTSRequest


class MacSayTTSProvider:
    provider_id = "local-say"
    model = "macOS say"
    capabilities = ProviderCapabilities(
        modality="tts",
        local=True,
        generation=True,
        options=("voice", "language", "speed", "wav", "sample_rate"),
    )

    def __init__(self, say: str | None = None, afconvert: str | None = None):
        self.say = say or shutil.which("say")
        self.afconvert = afconvert or shutil.which("afconvert")

    def voices(self) -> list[dict[str, str]]:
        if not self.say:
            return []
        result = subprocess.run([self.say, "-v", "?"], capture_output=True, text=True, check=False)
        voices = []
        for line in result.stdout.splitlines():
            match = re.match(r"^(.*?)\s+([a-z]{2}_[A-Z]{2})(?:\s|$)", line)
            if match:
                voices.append({"name": match.group(1).strip(), "language": match.group(2)})
        return voices

    def check(self) -> dict:
        if not self.say or not self.afconvert:
            return {
                "available": False,
                "reason": "macOS say and afconvert are required",
                "voices": [],
            }
        voices = self.voices()
        return {
            "available": bool(voices),
            "reason": None if voices else "No macOS speech voices found",
            "voices": voices,
        }

    def generate(self, request: TTSRequest, output_path: str) -> MediaResult:
        state = self.check()
        if not state["available"]:
            raise RuntimeError(f"Local TTS unavailable: {state['reason']}")
        if request.output_format.lower() != "wav":
            raise ValueError("macOS local TTS currently outputs WAV only")
        if not request.text.strip():
            raise ValueError("TTS text cannot be empty")
        if not 80 <= request.speed <= 450:
            raise ValueError("Speech speed must be between 80 and 450 words per minute")
        if not 8000 <= request.sample_rate <= 96000:
            raise ValueError("Sample rate must be between 8000 and 96000 Hz")
        voices = state["voices"]
        selected = request.voice
        if request.language and not selected:
            selected = next(
                (
                    v["name"]
                    for v in voices
                    if v["language"].lower().startswith(request.language.lower())
                ),
                None,
            )
            if not selected:
                raise ValueError(f"No installed macOS voice for language {request.language}")
        selected = selected or voices[0]["name"]
        if selected not in {v["name"] for v in voices}:
            raise ValueError(
                f"Voice '{selected}' is not installed. Use providers list to inspect voices."
            )
        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="videoforge-tts-") as temporary:
            aiff = Path(temporary) / "speech.aiff"
            result = subprocess.run(
                [
                    self.say,
                    "-v",
                    selected,
                    "-r",
                    str(request.speed),
                    "-o",
                    str(aiff),
                    "--",
                    request.text,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode or not aiff.is_file() or aiff.stat().st_size <= 4096:
                message = (
                    result.stderr.strip()
                    or "No audio was produced (system speech service may be unavailable)"
                )
                raise RuntimeError(f"macOS TTS failed: {message}")
            converted = subprocess.run(
                [
                    self.afconvert,
                    "-f",
                    "WAVE",
                    "-d",
                    f"LEI16@{request.sample_rate}",
                    str(aiff),
                    str(output),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if converted.returncode or not output.is_file():
                raise RuntimeError(f"Audio conversion failed: {converted.stderr.strip()}")
        try:
            with wave.open(str(output), "rb") as audio:
                duration = audio.getnframes() / audio.getframerate()
                rate = audio.getframerate()
        except (wave.Error, OSError) as exc:
            output.unlink(missing_ok=True)
            raise RuntimeError(f"TTS output is not a valid WAV: {exc}") from exc
        if duration <= 0:
            output.unlink(missing_ok=True)
            raise RuntimeError("TTS produced empty audio")
        return MediaResult(
            str(output),
            "audio/wav",
            duration,
            {
                "voice": selected,
                "language": request.language,
                "speed": request.speed,
                "sample_rate": rate,
            },
        )
