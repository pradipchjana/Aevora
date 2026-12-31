from __future__ import annotations

import importlib.util
import shutil
import wave
from pathlib import Path
from typing import ClassVar

from aevora.providers.base import MediaResult, ProviderCapabilities
from aevora.providers.tts.base import TTSRequest


class KokoroTTSProvider:
    provider_id = "kokoro"
    model = "hexgrad/Kokoro-82M"
    capabilities = ProviderCapabilities(
        modality="tts",
        local=True,
        generation=True,
        options=("text", "voice", "language", "speed", "wav", "24kHz"),
    )

    _LANGUAGES: ClassVar[dict[str, str]] = {
        "en": "a",
        "english": "a",
        "en-us": "a",
        "en-gb": "b",
        "hi": "h",
        "hindi": "h",
    }
    _DEFAULT_VOICES: ClassVar[dict[str, str]] = {
        "a": "af_heart",
        "b": "bf_emma",
        "h": "hf_alpha",
    }
    _VOICES: ClassVar[dict[str, set[str]]] = {
        "a": {
            "af_heart",
            "af_alloy",
            "af_aoede",
            "af_bella",
            "af_jessica",
            "af_kore",
            "af_nicole",
            "af_nova",
            "af_river",
            "af_sarah",
            "af_sky",
            "am_adam",
            "am_echo",
            "am_eric",
            "am_fenrir",
            "am_liam",
            "am_michael",
            "am_onyx",
            "am_puck",
            "am_santa",
        },
        "b": {
            "bf_alice",
            "bf_emma",
            "bf_isabella",
            "bf_lily",
            "bm_daniel",
            "bm_fable",
            "bm_george",
            "bm_lewis",
        },
        "h": {"hf_alpha", "hf_beta", "hm_omega", "hm_psi"},
    }

    def __init__(self):
        self._pipelines: dict[str, object] = {}

    def check(self) -> dict:
        if importlib.util.find_spec("kokoro") is None:
            return {
                "available": False,
                "reason": "Install the optional Kokoro dependencies in a supported Python 3.10-3.12 environment.",
            }
        if not shutil.which("espeak-ng"):
            return {
                "available": False,
                "reason": "Install espeak-ng; Kokoro uses it for Hindi and other language phonemization.",
            }
        return {
            "available": True,
            "reason": None,
            "model": self.model,
            "languages": ["en", "en-gb", "hi"],
            "voices": sorted(set.union(*self._VOICES.values())),
        }

    def generate(self, request: TTSRequest, output_path: str) -> MediaResult:
        state = self.check()
        if not state["available"]:
            raise RuntimeError(f"Kokoro TTS unavailable: {state['reason']}")
        if not request.text.strip():
            raise ValueError("TTS text cannot be empty")
        if request.output_format.lower() != "wav":
            raise ValueError("Kokoro TTS currently supports WAV output only")
        if request.sample_rate != 24000:
            raise ValueError("Kokoro TTS outputs 24000 Hz audio; request sample_rate=24000")
        if not 80 <= request.speed <= 450:
            raise ValueError("Speech speed must be between 80 and 450 words per minute")

        language = (request.language or "en").lower()
        try:
            lang_code = self._LANGUAGES[language]
        except KeyError as exc:
            supported = ", ".join(sorted(self._LANGUAGES))
            raise ValueError(
                f"Unsupported Kokoro language '{language}'; supported: {supported}"
            ) from exc
        voice = request.voice or self._DEFAULT_VOICES[lang_code]
        if voice not in self._VOICES[lang_code]:
            raise ValueError(
                f"Voice '{voice}' is not supported for Kokoro language '{language}'"
            )

        try:
            import numpy as np
            import soundfile as sf
            from kokoro import KPipeline
        except ImportError as exc:
            raise RuntimeError(
                "Kokoro synthesis dependencies are incomplete; install Aevora's optional TTS dependencies."
            ) from exc

        pipeline = self._pipelines.get(lang_code)
        if pipeline is None:
            pipeline = KPipeline(lang_code=lang_code)
            self._pipelines[lang_code] = pipeline
        audio_chunks = []
        for _graphemes, _phonemes, audio in pipeline(
            request.text,
            voice=voice,
            speed=request.speed / 175,
        ):
            if audio is not None:
                if hasattr(audio, "detach"):
                    audio = audio.detach().cpu().numpy()
                audio_chunks.append(np.asarray(audio, dtype=np.float32))
        if not audio_chunks:
            raise RuntimeError("Kokoro did not produce any audio")
        waveform = np.concatenate(audio_chunks)
        if waveform.size == 0:
            raise RuntimeError("Kokoro produced empty audio")

        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(output), waveform, 24000, subtype="PCM_16")
        try:
            with wave.open(str(output), "rb") as audio_file:
                duration = audio_file.getnframes() / audio_file.getframerate()
                sample_rate = audio_file.getframerate()
        except (wave.Error, OSError) as exc:
            output.unlink(missing_ok=True)
            raise RuntimeError(f"Kokoro output is not a valid WAV: {exc}") from exc
        if duration <= 0 or sample_rate != 24000:
            output.unlink(missing_ok=True)
            raise RuntimeError("Kokoro returned empty audio or an unexpected sample rate")
        return MediaResult(
            str(output),
            "audio/wav",
            duration,
            {
                "voice": voice,
                "language": language,
                "sample_rate": sample_rate,
                "speed": request.speed,
            },
        )
