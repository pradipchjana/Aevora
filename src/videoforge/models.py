from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from videoforge.rendering.schema import SceneDocument


class ScriptSection(BaseModel):
    heading: str
    narration: str
    estimated_seconds: float = Field(gt=0)


class ScriptDocument(BaseModel):
    title: str
    target_duration_seconds: int = Field(gt=0)
    audience: str = "general"
    sections: list[ScriptSection] = Field(min_length=1)


class Scene(BaseModel):
    id: str
    title: str
    duration_seconds: float = Field(gt=0)
    narration: str
    visual_description: str
    camera_movement: str = "slow dolly"
    objects: list[str] = Field(default_factory=list)
    transition: str = "cut"
    render: SceneDocument | None = None


class SceneManifest(BaseModel):
    project_title: str
    style: str = "cinematic 3D"
    aspect_ratio: str = "16:9"
    fps: int = 30
    scenes: list[Scene] = Field(min_length=1)


class ProjectResult(BaseModel):
    project_id: str
    project_dir: Path
    script_path: Path
    manifest_path: Path
    status: str
