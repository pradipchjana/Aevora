from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path

from aevora.rendering.blender import BlenderRenderer
from aevora.rendering.schema import SceneDocument


class BlenderMCPRenderer:
    """Render Aevora scenes through a running Blender MCP addon."""

    tool_name = "execute_blender_code"
    renderer_id = "blender-mcp"

    def __init__(self, project_dir: Path) -> None:
        self.project_dir = project_dir.resolve()
        self.worker = Path(__file__).with_name("blender_scene.py")
        self.config_path = self.project_dir / "blender-mcp.json"
        self.config = self._load_config()

    def _load_config(self) -> dict:
        config = (
            json.loads(self.config_path.read_text(encoding="utf-8"))
            if self.config_path.is_file()
            else {}
        )
        if not isinstance(config, dict):
            raise TypeError(f"{self.config_path} must contain a JSON object")
        command = config.get("command", "uvx")
        args = config.get("args", ["mcp-for-blender"])
        env = config.get("env", {})
        frames_per_call = config.get("frames_per_call", 1)
        timeout_seconds = config.get("timeout_seconds", 3600)
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Blender MCP command must be a non-empty string")
        if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
            raise ValueError("Blender MCP args must be an array of strings")
        if not isinstance(env, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in env.items()
        ):
            raise ValueError("Blender MCP env must be an object with string values")
        if (
            isinstance(frames_per_call, bool)
            or not isinstance(frames_per_call, int)
            or not 1 <= frames_per_call <= 120
        ):
            raise ValueError("Blender MCP frames_per_call must be between 1 and 120")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int | float)
            or timeout_seconds <= 0
        ):
            raise ValueError("Blender MCP timeout_seconds must be a positive number")
        try:
            port = int(env.get("BLENDER_PORT", "9876"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Blender MCP BLENDER_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ValueError("Blender MCP BLENDER_PORT must be between 1 and 65535")
        host = env.get("BLENDER_HOST", "127.0.0.1")
        if host not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Blender MCP must connect to a loopback host")
        return {
            "command": command,
            "args": args,
            "env": env,
            "frames_per_call": frames_per_call,
            "timeout_seconds": timeout_seconds,
        }

    def configuration_hash(self) -> str:
        command = self.config["command"]
        if not Path(command).is_file() and shutil.which(command) is None:
            raise RuntimeError(
                f"Blender MCP server command '{command}' was not found. "
                "Install uv or set the command in blender-mcp.json."
            )
        digest = hashlib.sha256()
        digest.update(self.worker.read_bytes())
        digest.update(
            json.dumps(
                {
                    "command": command,
                    "args": self.config["args"],
                    "frames_per_call": self.config["frames_per_call"],
                    "timeout_seconds": self.config["timeout_seconds"],
                    "blender_host": self.config["env"].get("BLENDER_HOST", "127.0.0.1"),
                    "blender_port": self.config["env"].get("BLENDER_PORT", "9876"),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        return digest.hexdigest()

    @staticmethod
    def asset_hash(scene: SceneDocument, asset_base: Path) -> str:
        return BlenderRenderer.asset_hash(scene, asset_base)

    def _server_environment(self) -> dict[str, str]:
        environment = {
            key: value
            for key, value in {
                "PATH": os.environ.get("PATH"),
                "HOME": os.environ.get("HOME"),
            }.items()
            if value is not None
        }
        environment.update(
            {
                "BLENDER_HOST": "127.0.0.1",
                "BLENDER_PORT": "9876",
                **self.config["env"],
            }
        )
        return environment

    def render_frames(
        self,
        scene: SceneDocument,
        frame_indices: list[int],
        output_dir: Path,
        asset_base: Path,
        on_frame=None,
    ) -> list[Path]:
        output_dir.mkdir(parents=True, exist_ok=True)
        paths = [output_dir / f"frame_{index:06d}.png" for index in frame_indices]
        for path in paths:
            path.unlink(missing_ok=True)
        asyncio.run(self._render_frames(scene, frame_indices, paths, asset_base, on_frame))
        for path in paths:
            BlenderRenderer.validate_png(path, scene.resolution.width, scene.resolution.height)
        return paths

    async def _render_frames(
        self,
        scene: SceneDocument,
        frame_indices: list[int],
        output_paths: list[Path],
        asset_base: Path,
        on_frame=None,
    ) -> None:
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError as exc:
            raise RuntimeError(
                "Blender MCP rendering requires the optional dependency. "
                'Install it with: pip install -e ".[blender-mcp]"'
            ) from exc

        server = StdioServerParameters(
            command=self.config["command"],
            args=self.config["args"],
            env=self._server_environment(),
        )
        request = {
            "scene": scene.model_dump(mode="json", by_alias=True),
            "assets": BlenderRenderer._asset_paths(scene, asset_base),
            "blendFile": BlenderRenderer._blend_path(scene, asset_base),
        }
        source = self.worker.read_text(encoding="utf-8")
        frame_size = self.config["frames_per_call"]
        async with (
            stdio_client(server) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            available = {tool.name for tool in (await session.list_tools()).tools}
            if self.tool_name not in available:
                raise RuntimeError(
                    f"Blender MCP server does not expose '{self.tool_name}'. "
                    f"Available tools: {', '.join(sorted(available)) or 'none'}"
                )
            for start in range(0, len(frame_indices), frame_size):
                frames = frame_indices[start : start + frame_size]
                paths = output_paths[start : start + frame_size]
                call_request = {
                    **request,
                    "frames": frames,
                    "outputPaths": [str(path.resolve()) for path in paths],
                }
                code = (
                    f"{source}\n"
                    f"render_scene_request({call_request!r}, preserve_scene=True)\n"
                )
                try:
                    result = await asyncio.wait_for(
                        session.call_tool(self.tool_name, {"code": code}),
                        timeout=self.config["timeout_seconds"],
                    )
                except TimeoutError as exc:
                    raise RuntimeError(
                        "Blender MCP render timed out after "
                        f"{self.config['timeout_seconds']:g} seconds"
                    ) from exc
                response_text = "\n".join(
                    content.text
                    for content in result.content
                    if getattr(content, "type", None) == "text"
                )
                if "Rejected by safe mode" in response_text:
                    raise RuntimeError(
                        f"Blender MCP safe mode rejected rendering: {response_text}"
                    )
                if result.isError or "Error executing code:" in response_text:
                    raise RuntimeError(f"Blender MCP render failed: {response_text}")
                for index, path in zip(frames, paths, strict=True):
                    if not path.is_file():
                        raise RuntimeError(
                            f"Blender MCP completed without writing frame {path.name}"
                        )
                    if on_frame:
                        on_frame(index, path)
