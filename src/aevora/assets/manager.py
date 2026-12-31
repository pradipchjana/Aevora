"""Content-addressed project assets backed by the existing SQLite runtime."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
import subprocess
import wave
from dataclasses import asdict, is_dataclass
from pathlib import Path
from uuid import uuid4

from aevora.core.persistence import ProjectStore
from aevora.providers.base import MediaProvider, MediaResult


class TransientProviderError(RuntimeError):
    """A provider error that the asset manager may retry."""


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def media_duration(path: Path) -> float | None:
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as audio:
                return audio.getnframes() / audio.getframerate()
        except (wave.Error, OSError):
            return None
    probe = shutil.which("ffprobe")
    if probe:
        result = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            try:
                return float(result.stdout.strip())
            except ValueError:
                pass
    afinfo = shutil.which("afinfo")
    if afinfo:
        result = subprocess.run([afinfo, str(path)], capture_output=True, text=True, check=False)
        match = re.search(r"estimated duration:\s*([0-9.]+)\s*sec", result.stdout)
        if result.returncode == 0 and match:
            return float(match.group(1))
    return None


def validate_media(path: Path, asset_type: str, mime_type: str) -> float | None:
    if asset_type == "image":
        header = path.read_bytes()[:12]
        if mime_type == "image/png" and header.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        if mime_type in {"image/jpeg", "image/jpg"} and header.startswith(b"\xff\xd8\xff"):
            return None
        raise ValueError(f"Provider output is not a valid supported image ({mime_type})")
    if asset_type in {"music", "narration", "sound_effect"}:
        if not mime_type.startswith("audio/"):
            raise ValueError(f"Provider output is not audio ({mime_type})")
        duration = media_duration(path)
        if mime_type == "audio/wav" and (duration is None or duration <= 0):
            raise ValueError("Provider output is not a valid non-empty WAV file")
        return duration
    return None


class AssetManager:
    def __init__(self, store: ProjectStore, project_id: str, project_dir: str | Path):
        self.store = store
        self.project_id = project_id
        self.project_dir = Path(project_dir).resolve()
        self.asset_dir = self.project_dir / "assets"

    @staticmethod
    def _request_data(request) -> dict:
        if is_dataclass(request):
            return asdict(request)
        if isinstance(request, dict):
            return request
        raise TypeError("Provider request must be a dataclass or dictionary")

    def _identity(self, asset_type: str, provider: MediaProvider, request: dict) -> tuple[str, str]:
        identity = json.dumps(
            {
                "asset_type": asset_type,
                "provider": provider.provider_id,
                "model": provider.model,
                "request": request,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(identity.encode()).hexdigest(), identity

    def generate(
        self,
        asset_type: str,
        provider: MediaProvider,
        request,
        scene_id: str | None = None,
        max_retries: int = 2,
        reuse_existing: bool = True,
    ) -> dict:
        request_data = self._request_data(request)
        request_hash, _ = self._identity(asset_type, provider, request_data)
        cached = self.store.cached_asset(self.project_id, request_hash) if reuse_existing else None
        if cached and self.validate_record(cached):
            self.store.record_asset_cached(self.project_id, cached["asset_id"], request_hash)
            return {**cached, "cached": True}
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if not provider.capabilities.generation:
            self.store.begin_asset_job(
                self.project_id, request_hash, provider.provider_id, provider.model, request_data
            )
            state = provider.check()
            error = state.get("reason") or (
                f"Provider '{provider.provider_id}' cannot generate {asset_type} assets"
            )
            self.store.fail_asset_job(self.project_id, request_hash, error)
            raise RuntimeError(error)
        extension = str(request_data.get("output_format", "bin")).lower().lstrip(".")
        extension = {"jpeg": "jpg", "wave": "wav"}.get(extension, extension)
        output = self.asset_dir / asset_type / f"{request_hash[:16]}-{uuid4().hex[:8]}.{extension}"
        attempt_limit = max_retries + 1
        for attempt in range(attempt_limit):
            self.store.begin_asset_job(
                self.project_id, request_hash, provider.provider_id, provider.model, request_data
            )
            try:
                result: MediaResult = provider.generate(request, str(output))
                path = Path(result.path).resolve()
                if not path.is_file() or path.stat().st_size <= 0:
                    raise RuntimeError("Provider returned without creating a non-empty asset")
                if not path.is_relative_to(self.project_dir):
                    raise ValueError("Provider output must be stored inside the project directory")
                duration = validate_media(path, asset_type, result.mime_type)
                record = {
                    "asset_id": uuid4().hex,
                    "asset_type": asset_type,
                    "scene_id": scene_id,
                    "file_path": str(path),
                    "mime_type": result.mime_type
                    or mimetypes.guess_type(path.name)[0]
                    or "application/octet-stream",
                    "file_size": path.stat().st_size,
                    "sha256": file_sha256(path),
                    "provider": provider.provider_id,
                    "model": provider.model,
                    "generation": {"request": request_data, **result.metadata},
                    "duration_seconds": duration or result.duration_seconds,
                }
                self.store.complete_asset_job(self.project_id, request_hash, record)
                return {
                    **record,
                    "request_hash": request_hash,
                    "status": "completed",
                    "cached": False,
                }
            except TransientProviderError as exc:
                output.unlink(missing_ok=True)
                if attempt + 1 == attempt_limit:
                    self.store.fail_asset_job(self.project_id, request_hash, str(exc))
                    raise
            except Exception as exc:
                output.unlink(missing_ok=True)
                self.store.fail_asset_job(
                    self.project_id, request_hash, f"{type(exc).__name__}: {exc}"
                )
                raise
        raise RuntimeError("Provider retry loop exited unexpectedly")

    def import_file(
        self,
        source: str | Path,
        asset_type: str = "music",
        scene_id: str | None = None,
        generation: dict | None = None,
    ) -> dict:
        return self.register_file(
            source,
            asset_type,
            scene_id=scene_id,
            provider="user-import",
            model=None,
            generation={"source": Path(source).name, **(generation or {})},
        )

    def register_file(
        self,
        source: str | Path,
        asset_type: str,
        *,
        scene_id: str | None,
        provider: str,
        model: str | None,
        generation: dict,
    ) -> dict:
        source_path = Path(source).expanduser().resolve()
        if not source_path.is_file() or source_path.stat().st_size == 0:
            raise FileNotFoundError(f"Audio asset is missing or empty: {source_path}")
        if asset_type in {"music", "narration", "sound_effect"}:
            mime = mimetypes.guess_type(source_path.name)[0] or "application/octet-stream"
            if not mime.startswith("audio/"):
                raise ValueError(f"Expected an audio file, got {mime}")
            source_duration = media_duration(source_path)
            if source_path.suffix.lower() == ".wav" and (
                source_duration is None or source_duration <= 0
            ):
                raise ValueError("Imported WAV file is invalid or has no duration")
        else:
            source_duration = None
        digest = file_sha256(source_path)
        request_data = {
            "source_sha256": digest,
            "source_name": source_path.name,
            "asset_type": asset_type,
            "provider": provider,
            "model": model,
            "generation": generation,
        }
        identity = json.dumps(request_data, sort_keys=True, separators=(",", ":"))
        request_hash = hashlib.sha256(identity.encode()).hexdigest()
        cached = self.store.cached_asset(self.project_id, request_hash)
        if cached and self.validate_record(cached):
            self.store.record_asset_cached(self.project_id, cached["asset_id"], request_hash)
            return {**cached, "cached": True}
        destination = self.asset_dir / asset_type / f"{digest[:16]}-{source_path.name}"
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_file() and file_sha256(destination) != digest:
            destination = destination.with_name(
                f"{digest[:16]}-{uuid4().hex[:8]}-{source_path.name}"
            )
        if not destination.exists():
            shutil.copy2(source_path, destination)
        if file_sha256(destination) != digest:
            raise RuntimeError("Imported asset copy failed SHA-256 validation")
        record = {
            "asset_id": uuid4().hex,
            "asset_type": asset_type,
            "scene_id": scene_id,
            "file_path": str(destination),
            "mime_type": mimetypes.guess_type(destination.name)[0] or "application/octet-stream",
            "file_size": destination.stat().st_size,
            "sha256": file_sha256(destination),
            "provider": provider,
            "model": model,
            "generation": request_data,
            "duration_seconds": source_duration,
        }
        self.store.begin_asset_job(self.project_id, request_hash, provider, model, request_data)
        self.store.complete_asset_job(self.project_id, request_hash, record)
        return {**record, "request_hash": request_hash, "status": "completed", "cached": False}

    @staticmethod
    def validate_record(record: dict) -> bool:
        path = Path(record["file_path"])
        try:
            return (
                path.is_file()
                and path.stat().st_size == record["file_size"]
                and file_sha256(path) == record["sha256"]
            )
        except OSError:
            return False

    def validate_all(self) -> list[dict]:
        results = []
        for record in self.store.assets(self.project_id):
            valid = self.validate_record(record)
            results.append(
                {"asset_id": record["asset_id"], "valid": valid, "path": record["file_path"]}
            )
        return results
