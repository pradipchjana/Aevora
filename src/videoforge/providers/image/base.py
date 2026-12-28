from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from videoforge.providers.base import MediaResult, ProviderCapabilities


@dataclass(frozen=True)
class ImageRequest:
    prompt: str
    negative_prompt: str | None = None
    width: int = 1024
    height: int = 1024
    aspect_ratio: str | None = None
    seed: int | None = None
    output_format: str = "png"

    def __post_init__(self) -> None:
        if not self.prompt.strip():
            raise ValueError("Image prompt cannot be empty")
        if self.width < 64 or self.height < 64:
            raise ValueError("Image dimensions must be at least 64 pixels")
        if self.output_format.lower() not in {"png", "jpg", "jpeg"}:
            raise ValueError("Image output format must be PNG or JPEG")


class ImageProvider(Protocol):
    provider_id: str
    model: str | None
    capabilities: ProviderCapabilities

    def check(self) -> dict: ...
    def generate(self, request: ImageRequest, output_path: str) -> MediaResult: ...
