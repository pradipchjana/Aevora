import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from aevora.assets import AssetManager
from aevora.compositor import ComposeConfig, Compositor
from aevora.compositor.pipeline import scene_timeline
from aevora.core.persistence import ProjectStore
from aevora.rendering.backend import sha256_file


def resolve_composition_output(
    project_dir: str | Path, output: str | Path | None
) -> Path:
    project_root = Path(project_dir).resolve()
    if output is None:
        return project_root / "output" / "final.mp4"
    destination = Path(output).expanduser()
    if destination.is_absolute():
        return destination
    working_directory_path = (Path.cwd() / destination).resolve()
    if working_directory_path.is_relative_to(project_root):
        return working_directory_path
    return project_root / destination


class ProjectCompositionService:
    def __init__(self, project_id: str, project_dir: Path, store: ProjectStore):
        self.project_id = project_id
        self.project_dir = project_dir
        self.store = store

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
        if not options.get("sound_effects"):
            options["sound_effects"] = [
                {
                    "path": item["file_path"],
                    "start": item.get("generation", {}).get("generation", {}).get(
                        "timeline_start", 0
                    ),
                    "volume": item.get("generation", {}).get("generation", {}).get(
                        "volume", 1.0
                    ),
                }
                for item in self.store.assets(self.project_id, "sound_effect")
                if AssetManager.validate_record(item)
            ]
        if not options.get("subtitles") and (self.project_dir / "captions.srt").is_file():
            options["subtitles"] = str(self.project_dir / "captions.srt")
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
        for audio_field in ("narration", "music", "subtitles"):
            audio_path = getattr(config, audio_field)
            if audio_path and not Path(audio_path).is_absolute():
                options[audio_field] = str(self.project_dir / audio_path)
        options["sound_effects"] = [
            {
                **asdict(cue),
                "path": str(
                    Path(cue.path)
                    if Path(cue.path).is_absolute()
                    else self.project_dir / cue.path
                ),
            }
            for cue in config.sound_effects
        ]
        config = ComposeConfig(**options)
        timeline = scene_timeline(self.project_dir, manifest)
        destination = resolve_composition_output(self.project_dir, output)
        normalized = asdict(config)
        inputs = [
            {
                "scene_id": item["scene_id"],
                "frame_paths": [str(path) for path in item["frames"]],
                "frame_hashes": [sha256_file(path) for path in item["frames"]],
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
                    for path in (
                        config.narration,
                        config.music,
                        *(cue.path for cue in config.sound_effects),
                    )
                    if path
                },
                "subtitle_hash": (
                    sha256_file(Path(config.subtitles))
                    if config.subtitles and Path(config.subtitles).is_file()
                    else "missing"
                    if config.subtitles
                    else None
                ),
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
