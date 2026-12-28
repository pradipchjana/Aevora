"""Dependency-injected registry for media providers."""

from __future__ import annotations

from videoforge.providers.base import MediaProvider


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, dict[str, MediaProvider]] = {}

    def register(self, provider: MediaProvider) -> None:
        modality = provider.capabilities.modality
        self._providers.setdefault(modality, {})[provider.provider_id] = provider

    def get(self, modality: str, provider_id: str) -> MediaProvider:
        try:
            return self._providers[modality][provider_id]
        except KeyError as exc:
            known = ", ".join(sorted(self._providers.get(modality, {}))) or "none"
            raise KeyError(
                f"Unknown {modality} provider '{provider_id}'. Registered: {known}"
            ) from exc

    def list(self) -> list[MediaProvider]:
        return [provider for group in self._providers.values() for provider in group.values()]
