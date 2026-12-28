import asyncio
import hashlib
import json
import math
import os
import re
import wave
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from videoforge.agents.scriptwriter import ScriptwriterAgent
from videoforge.agents.storyboard import StoryboardAgent
from videoforge.assets import AssetManager
from videoforge.compositor import ComposeConfig, Compositor
from videoforge.compositor.pipeline import scene_timeline
from videoforge.core.orchestrator import Orchestrator
from videoforge.core.persistence import ProjectStore
from videoforge.core.registry import AgentRegistry
from videoforge.models import ProjectResult
from videoforge.providers.image.base import ImageRequest
from videoforge.providers.image.local import LocalImageProvider
from videoforge.providers.music.base import MusicRequest
from videoforge.providers.music.local import LocalMusicProvider
from videoforge.providers.ollama import OllamaProvider
from videoforge.providers.registry import ProviderRegistry
from videoforge.providers.tts.base import TTSRequest
from videoforge.providers.tts.local import MacSayTTSProvider
from videoforge.rendering.backend import ThreeJSRenderer, sha256_file
from videoforge.rendering.schema import SceneDocument


class VideoProject:
    def __init__(self, *, project_id, project_dir, prompt, orchestrator, store, provider_registry):
        self.project_id = project_id
        self.project_dir = project_dir
        self.prompt = prompt
        self.orchestrator = orchestrator
        self.store = store
        self.provider_registry = provider_registry

    @property
    def assets(self) -> AssetManager:
        return AssetManager(self.store, self.project_id, self.project_dir)

    def _provider_settings(self, modality: str) -> tuple[str, str | None, int, bool]:
        path = self.project_dir / "providers.json"
        config = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        section = config.get("providers", {}).get(modality, {})
        default = {"image": "local", "tts": "local-say", "music": "local"}[modality]
        selected = (
            os.getenv(f"VIDEOFORGE_{modality.upper()}_PROVIDER")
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
        sample_rate: int = 22050,
    ) -> dict[str, object]:
        self.store.recover_interrupted(self.project_id)
        selected, model, retries, reuse = self._provider_settings("tts")
        settings_path = self.project_dir / "providers.json"
        if voice is None and settings_path.is_file():
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            voice = settings.get("providers", {}).get("tts", {}).get("voice")
        provider = self._provider_registry().get("tts", provider_id or selected)
        if model and provider.model != model:
            raise ValueError(
                f"Configured TTS model '{model}' is unavailable for provider '{provider.provider_id}'"
            )
        manager = self.assets
        if text is not None:
            asset = manager.generate(
                "narration",
                provider,
                TTSRequest(text, voice, language, speed, "wav", sample_rate),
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
                    TTSRequest(narration, voice, language, speed, "wav", sample_rate),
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
                provider="videoforge-concat",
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
        with self.store.project_lock(self.project_id):
            return self._compose_locked(output, resume=resume, config=config)

    def _compose_locked(
        self,
        output: str | Path | None,
        *,
        resume: bool,
        config: ComposeConfig | dict[str, object] | None,
    ) -> dict[str, object]:
        manifest_path = self.project_dir / "scene_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Scene manifest not found: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if "sceneId" in manifest:
            scene_id = manifest["sceneId"]
            manifest = {
                "fps": manifest.get("fps", 30),
                "scenes": [{"id": scene_id, "render": manifest, "fps": manifest.get("fps", 30)}],
            }
        project_config = self.project_dir / "compositor.json"
        options = {}
        if project_config.is_file():
            options = json.loads(project_config.read_text(encoding="utf-8"))
        options.update(asdict(config) if isinstance(config, ComposeConfig) else (config or {}))
        for kind in ("narration", "music"):
            if not options.get(kind):
                candidates = [
                    item
                    for item in self.store.assets(self.project_id, kind)
                    if item.get("scene_id") is None and AssetManager.validate_record(item)
                ]
                if candidates:
                    options[kind] = candidates[-1]["file_path"]
        config = ComposeConfig(**options)
        for audio_field in ("narration", "music"):
            audio_path = getattr(config, audio_field)
            if audio_path and not Path(audio_path).is_absolute():
                options[audio_field] = str(self.project_dir / audio_path)
        config = ComposeConfig(**options)
        timeline = scene_timeline(self.project_dir, manifest)
        destination = Path(output) if output else self.project_dir / "output" / "final.mp4"
        if not destination.is_absolute():
            destination = self.project_dir / destination
        normalized = asdict(config)
        inputs = [
            {
                "scene_id": item["scene_id"],
                "frame_paths": [str(p) for p in item["frames"]],
                "frame_hashes": [sha256_file(p) for p in item["frames"]],
                "fps": item["fps"],
                "resolution": item["resolution"],
                "transition": item["transition"],
            }
            for item in timeline
        ]
        identity = json.dumps(
            {
                "inputs": inputs,
                "config": normalized,
                "audio_hashes": {
                    path: sha256_file(Path(path)) if Path(path).is_file() else "missing"
                    for path in (config.narration, config.music)
                    if path
                },
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        input_hash = hashlib.sha256(identity.encode()).hexdigest()
        previous = self.store.composition(self.project_id)
        if (
            resume
            and previous
            and previous["input_hash"] == input_hash
            and previous["status"] == "completed"
            and destination.is_file()
            and sha256_file(destination) == previous["output"].get("sha256")
        ):
            return {"status": "cached", **previous["output"]}
        job_id = "default"
        self.store.begin_composition(
            self.project_id, job_id, input_hash, normalized, inputs, str(destination), resume=resume
        )
        try:
            result = Compositor().compose(timeline, destination, config)
            self.store.finish_composition(self.project_id, job_id, result)
            return {"status": "completed", "output_path": str(destination), **result}
        except Exception as exc:
            self.store.fail_composition(self.project_id, job_id, f"{type(exc).__name__}: {exc}")
            raise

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
                    "videoforge render <project-id>"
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

    def _render_scene_documents(
        self,
        requested_scene_id: str | None = None,
    ) -> list[SceneDocument]:
        manifest_path = self.project_dir / "scene_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Scene manifest not found: {manifest_path}")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        documents: list[SceneDocument] = []
        if isinstance(raw, dict) and "sceneId" in raw:
            document = SceneDocument.model_validate(raw)
            if requested_scene_id and requested_scene_id != document.scene_id:
                raise KeyError(f"No renderable scene found: {requested_scene_id}")
            documents.append(document)
            return documents
        if not isinstance(raw, dict) or not isinstance(raw.get("scenes"), list):
            raise TypeError("scene_manifest.json must contain a versioned scene or a scenes list")
        missing: list[str] = []
        for planned_scene in raw["scenes"]:
            if not isinstance(planned_scene, dict) or not isinstance(planned_scene.get("id"), str):
                raise TypeError("Each planned scene must have a string id")
            scene_id = planned_scene["id"]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", scene_id):
                raise ValueError(f"Invalid scene id for render path: {scene_id}")
            if requested_scene_id and requested_scene_id != scene_id:
                continue
            scene_path = self.project_dir / "scenes" / scene_id / "scene.json"
            data = planned_scene.get("render")
            if data is None and scene_path.is_file():
                data = json.loads(scene_path.read_text(encoding="utf-8"))
            if data is None:
                missing.append(scene_id)
                continue
            document = SceneDocument.model_validate(data)
            if document.scene_id != scene_id:
                raise ValueError(
                    f"Render manifest sceneId '{document.scene_id}' does not match "
                    f"storyboard scene id '{scene_id}'"
                )
            if (
                planned_scene.get("render") is not None
                and planned_scene.get("duration_seconds") is not None
                and abs(document.duration - float(planned_scene["duration_seconds"])) > 1e-6
            ):
                raise ValueError(f"Render duration for '{scene_id}' must match duration_seconds")
            documents.append(document)
        if requested_scene_id and not documents and not missing:
            raise KeyError(f"No renderable scene found: {requested_scene_id}")
        if missing:
            raise ValueError(
                "Scenes lack render definitions: "
                + ", ".join(missing)
                + ". Add versioned scene files at scenes/<scene-id>/scene.json."
            )
        if not documents:
            raise ValueError(
                "This storyboard has no renderable scene definitions. Add versioned "
                "scene files at scenes/<scene-id>/scene.json."
            )
        return documents

    def has_render_scenes(self) -> bool:
        try:
            raw = json.loads((self.project_dir / "scene_manifest.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return False
        if isinstance(raw, dict) and "sceneId" in raw:
            return True
        if not isinstance(raw, dict) or not isinstance(raw.get("scenes"), list):
            return False
        return any(
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and (
                item.get("render") is not None
                or (
                    re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", item["id"])
                    and (self.project_dir / "scenes" / item["id"] / "scene.json").is_file()
                )
            )
            for item in raw["scenes"]
        )

    async def render(
        self,
        scene_id: str | None = None,
        frame_range: tuple[int, int] | None = None,
        force: bool = False,
    ) -> list[dict[str, object]]:
        """Render selected scenes or frame ranges and persist scene checkpoints."""
        with self.store.project_lock(self.project_id):
            return await self._render_locked(scene_id, frame_range, force)

    async def _render_locked(
        self,
        scene_id: str | None,
        frame_range: tuple[int, int] | None,
        force: bool = False,
    ) -> list[dict[str, object]]:
        self.store.recover_interrupted(self.project_id)
        manifest_path = self.project_dir / "scene_manifest.json"
        manifest_hash = (
            hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            if manifest_path.is_file()
            else "missing"
        )
        stage_identity = json.dumps(
            {
                "manifest": manifest_hash,
                "scene": scene_id,
                "frames": frame_range,
                "force": force,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        stage_hash = hashlib.sha256(stage_identity.encode("utf-8")).hexdigest()
        run_id = self.store.start_run(self.project_id)
        self.store.begin_stage(self.project_id, run_id, "rendering", stage_hash)
        results: list[dict[str, object]] = []
        active_scene: str | None = None
        try:
            documents = self._render_scene_documents(scene_id)
            renderer = ThreeJSRenderer()
            renderer_hash = renderer.configuration_hash()
            for document in documents:
                total_frames = math.ceil(document.duration * document.fps)
                start, end = frame_range or (0, total_frames)
                if start < 0 or end <= start or end > total_frames:
                    raise ValueError(
                        f"Frame range {start}:{end} is outside scene '{document.scene_id}' "
                        f"(valid range 0:{total_frames})"
                    )
                requested = list(range(start, end))
                serialized = json.dumps(
                    document.model_dump(mode="json", by_alias=True),
                    sort_keys=True,
                    separators=(",", ":"),
                )
                asset_hash = renderer.asset_hash(document, self.project_dir)
                input_hash = hashlib.sha256(
                    f"{serialized}\0{asset_hash}\0{renderer_hash}".encode()
                ).hexdigest()
                output_dir = self.project_dir / "scenes" / document.scene_id / "frames"
                output_dir.mkdir(parents=True, exist_ok=True)
                scene_file = output_dir.parent / "scene.json"
                scene_file.write_text(
                    json.dumps(
                        document.model_dump(mode="json", by_alias=True),
                        indent=2,
                    ),
                    encoding="utf-8",
                )

                saved = {
                    row["frame_index"]: row
                    for row in self.store.rendered_frames(
                        self.project_id, document.scene_id, input_hash
                    )
                }
                valid_frames: dict[int, dict[str, object]] = {}
                for index in requested:
                    record = None if force else saved.get(index)
                    if not record:
                        continue
                    path = Path(str(record["output_path"]))
                    try:
                        renderer.validate_png(
                            path, document.resolution.width, document.resolution.height
                        )
                    except (FileNotFoundError, OSError, ValueError):
                        continue
                    if sha256_file(path) == record["sha256"]:
                        valid_frames[index] = record
                current = next(
                    (
                        row
                        for row in self.store.status(self.project_id)["render_scenes"]
                        if row["scene_id"] == document.scene_id
                    ),
                    None,
                )
                if (
                    len(valid_frames) == len(requested)
                    and current
                    and current["input_hash"] == input_hash
                    and current["status"] == "completed"
                ):
                    results.append(
                        {
                            "scene_id": document.scene_id,
                            "status": "cached",
                            "frames": [valid_frames[index] for index in requested],
                        }
                    )
                    continue

                active_scene = document.scene_id
                self.store.begin_render_scene(
                    self.project_id, run_id, document.scene_id, input_hash, renderer_hash
                )
                missing = [index for index in requested if index not in valid_frames]
                if missing:
                    paths = await asyncio.to_thread(
                        renderer.render_frames,
                        document,
                        missing,
                        output_dir,
                        self.project_dir,
                    )
                    for index, path in zip(missing, paths, strict=True):
                        frame_hash = sha256_file(path)
                        self.store.record_rendered_frame(
                            self.project_id,
                            document.scene_id,
                            input_hash,
                            index,
                            str(path),
                            frame_hash,
                        )
                        valid_frames[index] = {
                            "frame_index": index,
                            "output_path": str(path),
                            "sha256": frame_hash,
                        }
                output = {
                    "frames": [valid_frames[index] for index in requested],
                    "frame_range": [start, end],
                }
                self.store.complete_render_scene(
                    self.project_id, run_id, document.scene_id, input_hash, output
                )
                results.append(
                    {
                        "scene_id": document.scene_id,
                        "status": "completed",
                        **output,
                    }
                )
                active_scene = None
            self.store.complete_stage(
                self.project_id,
                run_id,
                "rendering",
                stage_hash,
                {"scenes": results},
            )
            self.store.finish_run(self.project_id, run_id, "completed")
            return results
        except Exception as exc:
            if active_scene:
                self.store.fail_render_scene(
                    self.project_id, run_id, active_scene, f"{type(exc).__name__}: {exc}"
                )
            self.store.fail_stage(
                self.project_id, run_id, "rendering", f"{type(exc).__name__}: {exc}"
            )
            self.store.finish_run(self.project_id, run_id, "failed")
            raise


class VideoForge:
    def __init__(
        self,
        model: str | None = None,
        output_dir: str | Path | None = None,
        ollama_base_url: str | None = None,
        on_stage=None,
    ):
        model = model or os.getenv("OLLAMA_MODEL", "qwen3:8b")
        base_url = ollama_base_url or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        self.output_dir = Path(output_dir or os.getenv("VIDEOFORGE_WORKSPACE", "./workspace"))
        self.llm = OllamaProvider(model=model, base_url=base_url)
        self.store = ProjectStore(self.output_dir / ".videoforge" / "runtime.sqlite3")
        self.provider_registry = ProviderRegistry()
        self.provider_registry.register(LocalImageProvider())
        self.provider_registry.register(MacSayTTSProvider())
        self.provider_registry.register(LocalMusicProvider())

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
        self.output_dir.mkdir(parents=True, exist_ok=True)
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
