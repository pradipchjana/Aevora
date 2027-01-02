from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from aevora.rendering.schema import SceneDocument

RenderedFrameCallback = Callable[[int, Path], None]


@dataclass(frozen=True)
class RenderProgress:
    scene_id: str
    renderer_id: str
    frame_index: int
    completed: int
    total: int
    path: Path


class Renderer(Protocol):
    renderer_id: str

    def configuration_hash(self) -> str: ...

    def asset_hash(self, scene: SceneDocument, asset_base: Path) -> str: ...

    def render_frames(
        self,
        scene: SceneDocument,
        frame_indices: list[int],
        output_dir: Path,
        asset_base: Path,
        on_frame: RenderedFrameCallback | None = None,
    ) -> list[Path]: ...

    @staticmethod
    def validate_png(path: Path, width: int, height: int) -> None: ...


class RenderProgressCallback(Protocol):
    def __call__(self, progress: RenderProgress) -> None: ...
