from videoforge.providers.base import ProviderCapabilities
from videoforge.providers.music.base import MusicRequest


class LocalMusicProvider:
    provider_id = "local"
    model = None
    capabilities = ProviderCapabilities(
        modality="music",
        local=True,
        generation=False,
        import_supported=True,
        options=("prompt", "duration", "mood", "genre", "intensity", "seed"),
    )

    def check(self) -> dict:
        return {
            "available": False,
            "reason": "No local music-generation model is installed. Import an existing audio file as a music asset.",
            "models": [],
        }

    def generate(self, request: MusicRequest, output_path: str):
        raise RuntimeError(self.check()["reason"])
