from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import subprocess
from pathlib import Path
from typing import Any

from aevora.rendering.protocol import RenderedFrameCallback
from aevora.rendering.schema import SceneDocument

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ThreeJSRenderer:
    """Python adapter for the versioned Node.js renderer contract."""

    renderer_id = "threejs"

    def __init__(self) -> None:
        self.node_dir = Path(__file__).parent / "node"

    def configuration_hash(self) -> str:
        digest = hashlib.sha256()
        inputs = [
            self.node_dir / "package.json",
            self.node_dir / "package-lock.json",
            self.node_dir / "tsconfig.json",
        ]
        inputs.extend(sorted((self.node_dir / "src").rglob("*.ts")))
        for path in inputs:
            if path.is_file():
                digest.update(path.relative_to(self.node_dir).as_posix().encode("utf-8"))
                digest.update(path.read_bytes())
        return digest.hexdigest()

    @staticmethod
    def _asset_path(key: str, value: str, asset_base: Path) -> Path:
        root = asset_base.resolve()
        relative = Path(value)
        if relative.is_absolute():
            raise ValueError(f"Asset '{key}' must use a project-relative path")
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"Asset '{key}' resolves outside its project directory")
        if not path.is_file():
            raise FileNotFoundError(f"Scene asset does not exist: {path}")
        return path

    @classmethod
    def _asset_data(cls, scene: SceneDocument, asset_base: Path) -> dict[str, str]:
        assets: dict[str, str] = {}
        for key, value in scene.assets.items():
            path = cls._asset_path(key, value, asset_base)
            mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            assets[key] = f"data:{mime_type};base64,{encoded}"
        return assets

    @classmethod
    def asset_hash(cls, scene: SceneDocument, asset_base: Path) -> str:
        digest = hashlib.sha256()
        for key, value in sorted(scene.assets.items()):
            path = cls._asset_path(key, value, asset_base)
            digest.update(key.encode("utf-8"))
            digest.update(path.read_bytes())
        return digest.hexdigest()

    def render_frames(
        self,
        scene: SceneDocument,
        frame_indices: list[int],
        output_dir: Path,
        asset_base: Path,
        on_frame: RenderedFrameCallback | None = None,
    ) -> list[Path]:
        request: dict[str, Any] = {
            "action": "render",
            "scene": scene.model_dump(mode="json", by_alias=True),
            "frames": frame_indices,
            "outputDir": str(output_dir.resolve()),
            "assets": self._asset_data(scene, asset_base),
        }
        renderer = self.node_dir / "dist" / "cli.js"
        if not renderer.is_file():
            raise RuntimeError(
                f"Three.js renderer is not built; run npm ci and npm run build in {self.node_dir}"
            )
        try:
            process = subprocess.run(
                ["node", str(renderer)],
                cwd=self.node_dir,
                input=json.dumps(request, separators=(",", ":")),
                text=True,
                capture_output=True,
                check=False,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("Node.js is required to render scenes") from exc
        if process.returncode != 0:
            message = process.stderr.strip() or process.stdout.strip()
            raise RuntimeError(f"Three.js rendering failed: {message}")
        try:
            result = json.loads(process.stdout)
            paths = [Path(item["path"]) for item in result["frames"]]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise RuntimeError("Three.js renderer returned an invalid JSON response") from exc
        if len(paths) != len(frame_indices):
            raise RuntimeError(
                f"Renderer returned {len(paths)} frames; expected {len(frame_indices)}"
            )
        for path in paths:
            self.validate_png(path, scene.resolution.width, scene.resolution.height)
        if on_frame:
            for index, path in zip(frame_indices, paths, strict=True):
                on_frame(index, path)
        return paths

    @staticmethod
    def validate_png(path: Path, width: int, height: int) -> None:
        with path.open("rb") as image:
            header = image.read(24)
        if len(header) != 24 or header[:8] != _PNG_SIGNATURE:
            raise ValueError(f"Renderer output is not a valid PNG: {path}")
        actual_width = int.from_bytes(header[16:20], "big")
        actual_height = int.from_bytes(header[20:24], "big")
        if (actual_width, actual_height) != (width, height):
            raise ValueError(
                f"Unexpected PNG dimensions for {path}: "
                f"{actual_width}x{actual_height}, expected {width}x{height}"
            )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as image:
        for chunk in iter(lambda: image.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
