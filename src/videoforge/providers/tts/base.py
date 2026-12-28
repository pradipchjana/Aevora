from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from videoforge.providers.base import MediaResult, ProviderCapabilities


@dataclass(frozen=True)
class TTSRequest:
    text: str
    voice: str | None = None
    language: str | None = None
    speed: int = 175
    output_format: str = "wav"
    sample_rate: int = 22050


class TTSProvider(Protocol):
    provider_id: str
    model: str | None
    capabilities: ProviderCapabilities

    def check(self) -> dict: ...
    def generate(self, request: TTSRequest, output_path: str) -> MediaResult: ...
