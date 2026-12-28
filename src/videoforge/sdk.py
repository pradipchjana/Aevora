import json
import os
import re
from pathlib import Path
from uuid import uuid4

from videoforge.agents.scriptwriter import ScriptwriterAgent
from videoforge.agents.storyboard import StoryboardAgent
from videoforge.core.orchestrator import Orchestrator
from videoforge.core.persistence import ProjectStore
from videoforge.core.registry import AgentRegistry
from videoforge.models import ProjectResult
from videoforge.providers.ollama import OllamaProvider


class VideoProject:
    def __init__(self, *, project_id, project_dir, prompt, orchestrator, store):
        self.project_id = project_id
        self.project_dir = project_dir
        self.prompt = prompt
        self.orchestrator = orchestrator
        self.store = store

    async def run(self) -> ProjectResult:
        with self.store.project_lock(self.project_id):
            return await self._run_locked()

    async def _run_locked(self) -> ProjectResult:
        self.store.recover_interrupted(self.project_id)
        run_id = self.store.start_run(self.project_id)
        state = {"project_id": self.project_id, "user_prompt": self.prompt}
        try:
            result = await self.orchestrator.execute(
                state, ["scriptwriter", "storyboard"],
                project_id=self.project_id, run_id=run_id,
            )

            script_path = self.project_dir / "script.json"
            manifest_path = self.project_dir / "scene_manifest.json"
            script_path.write_text(
                result["script"].model_dump_json(indent=2), encoding="utf-8"
            )
            manifest_path.write_text(
                result["manifest"].model_dump_json(indent=2), encoding="utf-8"
            )
            metadata = {
                "project_id": self.project_id,
                "prompt": self.prompt,
                "status": "planned",
                "next_step": "Connect a renderer adapter to scene_manifest.json",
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


class VideoForge:
    def __init__(
        self,
        model: str | None = None,
        output_dir: str | Path | None = None,
        ollama_base_url: str | None = None,
        on_stage=None,
    ):
        model = model or os.getenv("OLLAMA_MODEL", "qwen3:8b")
        base_url = ollama_base_url or os.getenv(
            "OLLAMA_BASE_URL", "http://localhost:11434"
        )
        self.output_dir = Path(
            output_dir or os.getenv("VIDEOFORGE_WORKSPACE", "./workspace")
        )
        self.llm = OllamaProvider(model=model, base_url=base_url)
        self.store = ProjectStore(self.output_dir / ".videoforge" / "runtime.sqlite3")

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
        )
