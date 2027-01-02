from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from contextlib import suppress
from pathlib import Path

from aevora.rendering.protocol import RenderedFrameCallback, Renderer
from aevora.rendering.schema import SceneDocument


class BlenderRenderer:
    """Render versioned Aevora scenes using a local Blender installation."""

    def __init__(self, project_dir: Path | None = None) -> None:
        config_path = project_dir / "blender.json" if project_dir else None
        config = json.loads(config_path.read_text(encoding="utf-8")) if (
            config_path and config_path.is_file()
        ) else {}
        if not isinstance(config, dict):
            raise TypeError(f"{config_path} must contain a JSON object")
        configured = os.getenv("AEVORA_BLENDER_PATH") or config.get("executable")
        if configured is not None and (not isinstance(configured, str) or not configured.strip()):
            raise ValueError("Blender executable must be a non-empty path string")
        self.executable = configured or shutil.which("blender")
        self.timeout_seconds = config.get("timeout_seconds", 3600)
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, int | float)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("Blender timeout_seconds must be a positive number")
        self.worker = Path(__file__).with_name("blender_worker.py")
        self.scene_worker = Path(__file__).with_name("blender_scene.py")

    def _require_executable(self) -> str:
        resolved = (
            self.executable
            if self.executable and Path(self.executable).is_file()
            else shutil.which(self.executable) if self.executable else None
        )
        if not resolved:
            raise RuntimeError(
                "Blender is required for this renderer. Install Blender or set AEVORA_BLENDER_PATH."
            )
        return resolved

    def configuration_hash(self) -> str:
        executable = self._require_executable()
        try:
            version = subprocess.run(
                [executable, "--version"],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Blender did not return its version within 15 seconds") from exc
        if version.returncode != 0:
            raise RuntimeError(f"Could not read Blender version: {version.stderr.strip()}")
        digest = hashlib.sha256()
        digest.update(str(Path(executable).resolve()).encode("utf-8"))
        digest.update(version.stdout.encode("utf-8"))
        digest.update(self.worker.read_bytes())
        digest.update(self.scene_worker.read_bytes())
        return digest.hexdigest()

    @staticmethod
    def _asset_paths(scene: SceneDocument, asset_base: Path) -> dict[str, str]:
        root = asset_base.resolve()
        assets = {}
        for key, value in scene.assets.items():
            relative = Path(value)
            if relative.is_absolute():
                raise ValueError(f"Asset '{key}' must use a project-relative path")
            path = (root / relative).resolve()
            if not path.is_relative_to(root):
                raise ValueError(f"Asset '{key}' resolves outside its project directory")
            if not path.is_file():
                raise FileNotFoundError(f"Scene asset does not exist: {path}")
            assets[key] = str(path)
        return assets

    @staticmethod
    def _blend_path(scene: SceneDocument, asset_base: Path) -> str | None:
        if not scene.blender_file:
            return None
        root = asset_base.resolve()
        path = (root / scene.blender_file).resolve()
        if not path.is_relative_to(root):
            raise ValueError("blenderFile resolves outside its project directory")
        if not path.is_file():
            raise FileNotFoundError(f"Blender scene file does not exist: {path}")
        return str(path)

    @classmethod
    def asset_hash(cls, scene: SceneDocument, asset_base: Path) -> str:
        digest = hashlib.sha256()
        for key, path in sorted(cls._asset_paths(scene, asset_base).items()):
            digest.update(key.encode("utf-8"))
            asset_path = Path(path)
            bundle = (
                sorted(item for item in asset_path.parent.rglob("*") if item.is_file())
                if asset_path.suffix.lower() in {".gltf", ".fbx", ".obj"}
                else [asset_path]
            )
            for bundled_path in bundle:
                digest.update(bundled_path.relative_to(asset_path.parent).as_posix().encode())
                digest.update(bundled_path.read_bytes())
        blend_path = cls._blend_path(scene, asset_base)
        if blend_path:
            digest.update(b"blenderFile")
            digest.update(Path(blend_path).read_bytes())
        return digest.hexdigest()

    def render_frames(
        self,
        scene: SceneDocument,
        frame_indices: list[int],
        output_dir: Path,
        asset_base: Path,
        on_frame: RenderedFrameCallback | None = None,
    ) -> list[Path]:
        executable = self._require_executable()
        output_dir.mkdir(parents=True, exist_ok=True)
        paths = [output_dir / f"frame_{index:06d}.png" for index in frame_indices]
        request = {
            "scene": scene.model_dump(mode="json", by_alias=True),
            "frames": frame_indices,
            "outputPaths": [str(path.resolve()) for path in paths],
            "assets": self._asset_paths(scene, asset_base),
            "blendFile": self._blend_path(scene, asset_base),
        }
        with tempfile.TemporaryDirectory(prefix="aevora-blender-") as temporary_dir:
            request_path = Path(temporary_dir) / "request.json"
            error_path = Path(temporary_dir) / "error.txt"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            for path in paths:
                path.unlink(missing_ok=True)
            process = subprocess.Popen(
                [
                    executable,
                    "--background",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python",
                    str(self.worker),
                    "--",
                    str(request_path),
                    str(error_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            stdout_queue: queue.Queue[str | None] = queue.Queue()
            stdout_lines: deque[str] = deque(maxlen=200)
            stderr_lines: deque[str] = deque(maxlen=200)

            def read_lines(stream, destination, forward=False):
                try:
                    for line in iter(stream.readline, ""):
                        destination.append(line)
                        if forward:
                            stdout_queue.put(line)
                finally:
                    if forward:
                        stdout_queue.put(None)

            stdout_thread = threading.Thread(
                target=read_lines, args=(process.stdout, stdout_lines, True), daemon=True
            )
            stderr_thread = threading.Thread(
                target=read_lines, args=(process.stderr, stderr_lines), daemon=True
            )
            stdout_thread.start()
            stderr_thread.start()
            expected = {
                index: path.resolve() for index, path in zip(frame_indices, paths, strict=True)
            }
            reported: set[int] = set()
            deadline = time.monotonic() + self.timeout_seconds
            timed_out = False
            try:
                while process.poll() is None or not stdout_queue.empty():
                    if time.monotonic() >= deadline and process.poll() is None:
                        timed_out = True
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                        break
                    try:
                        line = stdout_queue.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if line is None:
                        continue
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("event") != "frame":
                        continue
                    index = event.get("frame_index")
                    if index not in expected or index in reported:
                        process.terminate()
                        raise RuntimeError(f"Blender worker returned an unexpected frame event: {event}")
                    event_path = Path(event.get("output_path", "")).resolve()
                    if event_path != expected[index]:
                        process.terminate()
                        raise RuntimeError(f"Blender worker returned an unexpected frame path: {event}")
                    self.validate_png(event_path, scene.resolution.width, scene.resolution.height)
                    reported.add(index)
                    if on_frame:
                        on_frame(index, event_path)
                process.wait()
            except BaseException:
                if process.poll() is None:
                    process.terminate()
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=5)
                    if process.poll() is None:
                        process.kill()
                raise
            finally:
                stdout_thread.join(timeout=5)
                stderr_thread.join(timeout=5)
            worker_error = (
                error_path.read_text(encoding="utf-8") if error_path.is_file() else ""
            )
            logs = "".join(stderr_lines).strip() or "".join(stdout_lines).strip()
        if timed_out:
            raise RuntimeError(
                f"Blender rendering timed out after {self.timeout_seconds:g} seconds. "
                f"Last output: {logs[-4000:]}"
            )
        if worker_error:
            raise RuntimeError(f"Blender rendering failed: {worker_error.strip()}")
        if process.returncode:
            raise RuntimeError(f"Blender rendering failed: {logs[-4000:]}")
        if any(not path.is_file() for path in paths):
            raise RuntimeError("Blender completed without writing every requested frame")
        for path in paths:
            self.validate_png(path, scene.resolution.width, scene.resolution.height)
        if reported != set(frame_indices):
            raise RuntimeError(
                f"Blender reported frames {sorted(reported)}; expected {sorted(frame_indices)}"
            )
        return paths

    @staticmethod
    def validate_png(path: Path, width: int, height: int) -> None:
        with path.open("rb") as image:
            header = image.read(24)
        if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Renderer output is not a valid PNG: {path}")
        actual = (int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big"))
        if actual != (width, height):
            raise ValueError(
                f"Unexpected PNG dimensions for {path}: "
                f"{actual[0]}x{actual[1]}, expected {width}x{height}"
            )


def create_renderer(renderer_id: str, project_dir: Path | None = None) -> Renderer:
    if renderer_id == "threejs":
        from aevora.rendering.backend import ThreeJSRenderer

        return ThreeJSRenderer()
    if renderer_id in {"blender", "blender-cli"}:
        if (
            renderer_id == "blender"
            and project_dir
            and (project_dir / "blender-mcp.json").is_file()
        ):
            from aevora.rendering.blender_mcp import BlenderMCPRenderer

            return BlenderMCPRenderer(project_dir)
        return BlenderRenderer(project_dir)
    if renderer_id == "blender-mcp":
        if project_dir is None:
            raise ValueError("A project directory is required for the Blender MCP renderer")
        from aevora.rendering.blender_mcp import BlenderMCPRenderer

        return BlenderMCPRenderer(project_dir)
    raise ValueError(
        f"Unknown renderer '{renderer_id}'. Choose 'threejs', 'blender', "
        "'blender-cli', or 'blender-mcp'."
    )
