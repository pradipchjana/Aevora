from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from videoforge.providers.base import MediaResult, ProviderCapabilities


@dataclass(frozen=True)
class MusicRequest:
    prompt: str
    duration_seconds: float
    mood: str | None = None
    genre: str | None = None
    intensity: float | None = None
    seed: int | None = None
    output_format: str = "wav"

    def __post_init__(self) -> None:
        if not self.prompt.strip():
            raise ValueError("Music prompt cannot be empty")
        if self.duration_seconds <= 0:
            raise ValueError("Music duration must be positive")
        if self.intensity is not None and not 0 <= self.intensity <= 1:
            raise ValueError("Music intensity must be between 0 and 1")


class MusicProvider(Protocol):
    provider_id: str
    model: str | None
    capabilities: ProviderCapabilities

    def check(self) -> dict: ...
    def generate(self, request: MusicRequest, output_path: str) -> MediaResult: ...
