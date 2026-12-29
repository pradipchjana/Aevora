from __future__ import annotations

from aevora.providers.base import ProviderCapabilities
from aevora.providers.image.base import ImageRequest


class LocalImageProvider:
    """Honest placeholder adapter until a supported local diffusion backend is installed."""

    provider_id = "local"
    model = None
    capabilities = ProviderCapabilities(
        modality="image",
        local=True,
        generation=False,
        options=("prompt", "negative_prompt", "size", "seed"),
    )

    def check(self) -> dict:
        return {
            "available": False,
            "reason": "No supported local image-generation backend/model is configured. Ollama text models do not provide image generation.",
            "models": [],
        }

    def generate(self, request: ImageRequest, output_path: str):
        raise RuntimeError(self.check()["reason"])
