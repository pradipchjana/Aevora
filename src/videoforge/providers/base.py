from dataclasses import dataclass
from typing import Any, Protocol


class LLMProvider(Protocol):
    async def generate(self, *, system: str, prompt: str) -> str: ...


@dataclass(frozen=True)
class ProviderCapabilities:
    modality: str
    local: bool
    generation: bool
    import_supported: bool = False
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class MediaResult:
    path: str
    mime_type: str
    duration_seconds: float | None
    metadata: dict[str, Any]


class MediaProvider(Protocol):
    provider_id: str
    model: str | None
    capabilities: ProviderCapabilities

    def check(self) -> dict[str, Any]: ...
