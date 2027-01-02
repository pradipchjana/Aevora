import json
import os
import re
import wave
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from dotenv import find_dotenv, load_dotenv

from aevora.agents.scriptwriter import ScriptwriterAgent
from aevora.agents.storyboard import StoryboardAgent
from aevora.assets import AssetManager
from aevora.audio.subtitles import align_audio_text, generate_srt, word_captions
from aevora.compositor import ComposeConfig
from aevora.compositor.service import ProjectCompositionService
from aevora.core.orchestrator import Orchestrator
from aevora.core.persistence import ProjectStore
from aevora.core.registry import AgentRegistry
from aevora.models import ProjectResult
from aevora.providers.image.base import ImageRequest
from aevora.providers.image.local import LocalImageProvider
from aevora.providers.music.base import MusicRequest
from aevora.providers.music.local import LocalMusicProvider
from aevora.providers.music.procedural import ProceduralMusicProvider
from aevora.providers.ollama import OllamaProvider
from aevora.providers.registry import ProviderRegistry
from aevora.providers.tts.base import TTSRequest
from aevora.providers.tts.kokoro import KokoroTTSProvider
from aevora.providers.tts.local import MacSayTTSProvider
from aevora.rendering.protocol import RenderProgress
from aevora.rendering.service import ProjectRenderService

_ENV_FILE = find_dotenv(usecwd=True)
if _ENV_FILE:
    load_dotenv(_ENV_FILE)


class VideoProject:
    def __init__(
        self,
        *,
        project_id: str,
        project_dir: Path,
        prompt: str,
        orchestrator: Orchestrator,
        store: ProjectStore,
        provider_registry: ProviderRegistry,
    ):
        self.project_id = project_id
        self.project_dir = project_dir
        self.prompt = prompt
        self.orchestrator = orchestrator
        self.store = store
        self.provider_registry = provider_registry
        self._render_service = ProjectRenderService(project_id, project_dir, store)
        self._composition_service = ProjectCompositionService(project_id, project_dir, store)

    @property
    def assets(self) -> AssetManager:
        return AssetManager(self.store, self.project_id, self.project_dir)

    def _provider_settings(self, modality: str) -> tuple[str, str | None, int, bool]:
        path = self.project_dir / "providers.json"
        config = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        section = config.get("providers", {}).get(modality, {})
        default = {"image": "local", "tts": "kokoro", "music": "procedural"}[modality]
        selected = (
            os.getenv(f"AEVORA_{modality.upper()}_PROVIDER")
            or section.get("provider")
            or default
        )
        model = section.get("model")
        retries = int(config.get("generation", {}).get("max_retries", 2))
        if retries < 0:
            raise ValueError("generation.max_retries cannot be negative")
        reuse = bool(config.get("generation", {}).get("reuse_existing_assets", True))
        return selected, model, retries, reuse

    def generate_narration(
        self,
        text: str | None = None,
        *,
        scene_id: str | None = None,
        provider_id: str | None = None,
        voice: str | None = None,
        language: str | None = None,
        speed: int = 175,
        sample_rate: int | None = None,
    ) -> dict[str, object]:
        self.store.recover_interrupted(self.project_id)
        selected, model, retries, reuse = self._provider_settings("tts")
        settings_path = self.project_dir / "providers.json"
        if voice is None and settings_path.is_file():
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            voice = settings.get("providers", {}).get("tts", {}).get("voice")
        provider = self._provider_registry().get("tts", provider_id or selected)
        output_sample_rate = sample_rate or (
            24000 if provider.provider_id == "kokoro" else 22050
        )
        if model and provider.model != model:
            raise ValueError(
                f"Configured TTS model '{model}' is unavailable for provider '{provider.provider_id}'"
            )
        manager = self.assets
        if text is not None:
            asset = manager.generate(
                "narration",
                provider,
                TTSRequest(text, voice, language, speed, "wav", output_sample_rate),
                scene_id=scene_id,
                max_retries=retries,
                reuse_existing=reuse,
            )
            return {"segments": [asset], "combined": asset if scene_id is None else None}
        manifest = json.loads(
            (self.project_dir / "scene_manifest.json").read_text(encoding="utf-8")
        )
        scenes = manifest.get("scenes", [])
        if scene_id:
            scenes = [item for item in scenes if item.get("id") == scene_id]
            if not scenes:
                raise KeyError(f"No scene found: {scene_id}")
        segments = []
        for scene in scenes:
            narration = str(scene.get("narration", "")).strip()
            if not narration:
                continue
            segments.append(
                manager.generate(
                    "narration",
                    provider,
                    TTSRequest(narration, voice, language, speed, "wav", output_sample_rate),
                    scene_id=scene.get("id"),
                    max_retries=retries,
                    reuse_existing=reuse,
                )
            )
        if not segments:
            raise ValueError("No narration text found in selected project scenes")
        combined = None
        if not scene_id:
            combined_path = self.project_dir / "assets" / "work" / "project-narration.wav"
            combined_path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(segments[0]["file_path"], "rb") as first:
                params = first.getparams()
                frame_data = [first.readframes(first.getnframes())]
            for segment in segments[1:]:
                with wave.open(segment["file_path"], "rb") as part:
                    if part.getparams()[:3] != params[:3]:
                        raise ValueError("TTS segments have incompatible WAV formats")
                    frame_data.append(part.readframes(part.getnframes()))
            with wave.open(str(combined_path), "wb") as joined:
                joined.setparams(params)
                for data in frame_data:
                    joined.writeframes(data)
            combined = manager.register_file(
                combined_path,
                "narration",
                scene_id=None,
                provider="aevora-concat",
                model=None,
                generation={"ordered_asset_ids": [item["asset_id"] for item in segments]},
            )
        return {"segments": segments, "combined": combined}

    def generate_image(
        self, request: ImageRequest, *, scene_id: str | None = None, provider_id: str | None = None
    ) -> dict:
        self.store.recover_interrupted(self.project_id)
        selected, model, retries, reuse = self._provider_settings("image")
        provider = self._provider_registry().get("image", provider_id or selected)
        if model and provider.model != model:
            raise ValueError(
                f"Configured image model '{model}' is unavailable for provider '{provider.provider_id}'"
            )
        return self.assets.generate(
            "image",
            provider,
            request,
            scene_id=scene_id,
            max_retries=retries,
            reuse_existing=reuse,
        )

    def generate_music(self, request: MusicRequest, *, provider_id: str | None = None) -> dict:
        self.store.recover_interrupted(self.project_id)
        selected, model, retries, reuse = self._provider_settings("music")
        provider = self._provider_registry().get("music", provider_id or selected)
        if model and provider.model != model:
            raise ValueError(
                f"Configured music model '{model}' is unavailable for provider '{provider.provider_id}'"
            )
        return self.assets.generate(
            "music",
            provider,
            request,
            max_retries=retries,
            reuse_existing=reuse,
        )

    def import_sound_effect(
        self,
        file: str | Path,
        *,
        start_seconds: float,
        volume: float = 1.0,
    ) -> dict:
        if start_seconds < 0:
            raise ValueError("Sound-effect start time cannot be negative")
        if not 0 <= volume <= 10:
            raise ValueError("Sound-effect volume must be between 0 and 10")
        return self.assets.import_file(
            file,
            "sound_effect",
            generation={"timeline_start": start_seconds, "volume": volume},
        )

    def import_model(self, file: str | Path) -> dict:
        return self.assets.import_model(file)

    def generate_subtitles(self, language: str = "en") -> dict[str, object]:
        manifest_path = self.project_dir / "scene_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Scene manifest not found: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        scenes = manifest.get("scenes", [])
        if not isinstance(scenes, list) or not scenes:
            raise ValueError("Scene manifest must contain scenes for subtitle alignment")
        available: dict[str, dict] = {}
        for record in self.store.assets(self.project_id, "narration"):
            scene_id = record.get("scene_id")
            if scene_id and AssetManager.validate_record(record):
                available[scene_id] = record
        captions = []
        offset = 0.0
        for scene in scenes:
            scene_id = scene.get("id") or scene.get("sceneId")
            duration = float(
                scene.get("duration_seconds", (scene.get("render") or {}).get("duration", 0))
            )
            narration = str(scene.get("narration", "")).strip()
            if narration:
                record = available.get(scene_id)
                if not record:
                    raise FileNotFoundError(
                        f"No valid narration asset exists for scene '{scene_id}'"
                    )
                timings = align_audio_text(record["file_path"], narration, language)
                captions.extend(word_captions(timings, offset=offset))
            offset += duration
        if not captions:
            raise ValueError("No scene narration was available for subtitle generation")
        output = self.project_dir / "captions.srt"
        output.write_text(generate_srt(captions), encoding="utf-8")
        return {
            "path": str(output),
            "caption_count": len(captions),
            "language": language,
        }

    def _provider_registry(self) -> ProviderRegistry:
        return self.provider_registry

    def compose(
        self,
        output: str | Path | None = None,
        *,
        resume: bool = False,
        config: ComposeConfig | dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Encode already rendered scenes. This never invokes the scene renderer."""
        return self._composition_service.compose(output, resume=resume, config=config)

    async def run(self) -> ProjectResult:
        with self.store.project_lock(self.project_id):
            return await self._run_locked()

    async def _run_locked(self) -> ProjectResult:
        self.store.recover_interrupted(self.project_id)
        run_id = self.store.start_run(self.project_id)
        state = {"project_id": self.project_id, "user_prompt": self.prompt}
        try:
            result = await self.orchestrator.execute(
                state,
                ["scriptwriter", "storyboard"],
                project_id=self.project_id,
                run_id=run_id,
            )

            script_path = self.project_dir / "script.json"
            manifest_path = self.project_dir / "scene_manifest.json"
            script_path.write_text(result["script"].model_dump_json(indent=2), encoding="utf-8")
            manifest_path.write_text(
                result["manifest"].model_dump_json(indent=2, by_alias=True),
                encoding="utf-8",
            )
            metadata = {
                "project_id": self.project_id,
                "prompt": self.prompt,
                "status": "planned",
                "next_step": (
                    "Add versioned per-scene render definitions, then run "
                    "aevora render <project-id>"
                ),
            }
            (self.project_dir / "project.json").write_text(
                json.dumps(metadata, indent=2), encoding="utf-8"
            )
            self.store.finish_run(self.project_id, run_id, "completed")
            return ProjectResult(
                project_id=self.project_id,
                project_dir=self.project_dir,
                script_path=script_path,
                manifest_path=manifest_path,
                status="planned",
            )
        except Exception:
            self.store.finish_run(self.project_id, run_id, "failed")
            raise

    def has_render_scenes(self) -> bool:
        return self._render_service.has_render_scenes()

    async def render(
        self,
        scene_id: str | None = None,
        frame_range: tuple[int, int] | None = None,
        force: bool = False,
        renderer: str = "threejs",
        on_progress: Callable[[RenderProgress], None] | None = None,
    ) -> list[dict[str, object]]:
        """Render selected scenes or frame ranges and persist scene checkpoints."""
        return await self._render_service.render(
            scene_id, frame_range, force, renderer, on_progress
        )


class Aevora:
    def __init__(
        self,
        model: str | None = None,
        output_dir: str | Path | None = None,
        ollama_base_url: str | None = None,
        on_stage=None,
    ):
        model = model or os.getenv("OLLAMA_MODEL", "qwen3:8b")
        base_url = ollama_base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        configured_workspace = output_dir or os.getenv("AEVORA_WORKSPACE", "./workspace")
        workspace_path = Path(configured_workspace).expanduser()
        if not workspace_path.is_absolute() and output_dir is None and _ENV_FILE:
            workspace_path = Path(_ENV_FILE).resolve().parent / workspace_path
        self.output_dir = workspace_path.resolve()
        self.llm = OllamaProvider(model=model, base_url=base_url)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        runtime_database = self.output_dir / ".aevora.sqlite3"
        ProjectStore.migrate_legacy_database(
            self.output_dir / ".aevora" / "runtime.sqlite3", runtime_database
        )
        self.store = ProjectStore(runtime_database)
        self.store.normalize_project_directories(self.output_dir)
        self.provider_registry = ProviderRegistry()
        self.provider_registry.register(LocalImageProvider())
        self.provider_registry.register(MacSayTTSProvider())
        self.provider_registry.register(KokoroTTSProvider())
        self.provider_registry.register(LocalMusicProvider())
        self.provider_registry.register(ProceduralMusicProvider())

        registry = AgentRegistry()
        registry.register(ScriptwriterAgent(self.llm))
        registry.register(StoryboardAgent(self.llm))
        self.orchestrator = Orchestrator(registry, on_stage=on_stage, store=self.store)

    def open(self, project_id: str) -> VideoProject:
        metadata = self.store.project(project_id)
        return VideoProject(
            project_id=project_id,
            project_dir=Path(metadata["project_dir"]),
            prompt=metadata["prompt"],
            orchestrator=self.orchestrator,
            store=self.store,
            provider_registry=self.provider_registry,
        )

    async def create(self, prompt: str) -> VideoProject:
        if not prompt.strip():
            raise ValueError("Prompt cannot be empty")
        project_id = re.sub(r"[^a-zA-Z0-9-]+", "-", prompt.lower()).strip("-")[:32]
        project_id = f"{project_id or 'video'}-{uuid4().hex[:8]}"
        project_dir = self.output_dir / project_id
        project_dir.mkdir(parents=True, exist_ok=False)
        self.store.create_project(project_id, project_dir, prompt)
        return VideoProject(
            project_id=project_id,
            project_dir=project_dir,
            prompt=prompt,
            orchestrator=self.orchestrator,
            store=self.store,
            provider_registry=self.provider_registry,
        )

