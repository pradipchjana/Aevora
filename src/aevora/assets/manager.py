"""Content-addressed project assets backed by the existing SQLite runtime."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shlex
import shutil
import struct
import subprocess
import wave
from dataclasses import asdict, is_dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit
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


def _model_bundle(source: Path) -> tuple[str, list[tuple[Path, str]]]:
    root = source.parent.resolve()
    files: dict[str, Path] = {}

    def include(relative: str) -> Path:
        uri = urlsplit(relative)
        decoded = unquote(uri.path)
        candidate = Path(decoded)
        if (
            uri.scheme
            or uri.netloc
            or candidate.is_absolute()
            or "\\" in decoded
            or ".." in candidate.parts
        ):
            raise ValueError(f"Model bundle contains an unsafe path: {relative}")
        path = (root / candidate).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Model bundle references a missing or external file: {relative}")
        files[path.relative_to(root).as_posix()] = path
        return path

    main = include(source.name)
    suffix = source.suffix.lower()
    if suffix == ".glb":
        if main.stat().st_size < 20:
            raise ValueError("GLB file is truncated")
        with main.open("rb") as file:
            magic, version, declared_size = struct.unpack("<4sII", file.read(12))
            if magic != b"glTF" or version != 2 or declared_size != main.stat().st_size:
                raise ValueError("GLB file has an invalid glTF 2.0 header")
            offset = 12
            document = None
            while offset < declared_size:
                chunk_header = file.read(8)
                if len(chunk_header) != 8:
                    raise ValueError("GLB file contains a truncated chunk header")
                chunk_length, chunk_type = struct.unpack("<I4s", chunk_header)
                offset += 8
                if chunk_length % 4 or offset + chunk_length > declared_size:
                    raise ValueError("GLB file contains an invalid chunk length")
                if document is None:
                    if chunk_type != b"JSON":
                        raise ValueError("GLB file must begin with a JSON chunk")
                    try:
                        document = json.loads(file.read(chunk_length).rstrip(b" \t\r\n\0"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise ValueError("GLB JSON chunk is invalid") from exc
                else:
                    file.seek(chunk_length, 1)
                offset += chunk_length
        if not isinstance(document, dict) or not str(
            document.get("asset", {}).get("version", "")
        ).startswith("2."):
            raise ValueError("Only glTF 2.0 assets are supported")
    elif suffix == ".gltf":
        try:
            document = json.loads(main.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("glTF file is not valid UTF-8 JSON") from exc
        if not isinstance(document, dict) or not str(
            document.get("asset", {}).get("version", "")
        ).startswith("2."):
            raise ValueError("Only glTF 2.0 assets are supported")
    else:
        document = None

    if document is not None:
        for resource in (*document.get("buffers", []), *document.get("images", [])):
            uri = resource.get("uri") if isinstance(resource, dict) else None
            if uri is None:
                continue
            if not isinstance(uri, str):
                raise TypeError("glTF resource URI values must be strings")
            if uri.startswith("data:"):
                continue
            resource_path = include(uri.split("?", 1)[0].split("#", 1)[0])
            byte_length = resource.get("byteLength") if isinstance(resource, dict) else None
            if byte_length is not None and resource_path.stat().st_size < byte_length:
                raise ValueError(f"glTF resource is shorter than its byteLength: {uri}")
    elif suffix == ".obj":
        text = main.read_text(encoding="utf-8", errors="strict")
        records = [line.split(maxsplit=1)[0] for line in text.splitlines() if line.split()]
        if "v" not in records or "f" not in records:
            raise ValueError("OBJ file must contain vertex and face records")
        material_paths = []
        for line in text.splitlines():
            if line.startswith("mtllib "):
                material_paths.extend(shlex.split(line[7:]))
        for relative in material_paths:
            material = include(relative)
            for line in material.read_text(encoding="utf-8", errors="strict").splitlines():
                command = line.split(maxsplit=1)
                if len(command) == 2 and command[0].lower() in {
                    "map_ka",
                    "map_kd",
                    "map_ks",
                    "map_ke",
                    "map_ns",
                    "map_d",
                    "bump",
                    "map_bump",
                    "disp",
                    "decal",
                    "norm",
                }:
                    texture = shlex.split(command[1])[-1]
                    include(texture)
    elif suffix == ".fbx":
        with main.open("rb") as file:
            header = file.read(1024)
        if not header.startswith(b"Kaydara FBX Binary") and b"FBXHeaderExtension" not in header:
            raise ValueError("FBX file has an invalid header")
        sidecar = root / f"{source.stem}.fbm"
        if sidecar.is_dir():
            for path in sidecar.rglob("*"):
                if path.is_file():
                    include(path.relative_to(root).as_posix())
    else:
        raise ValueError("Supported model formats are GLB, glTF, FBX, and OBJ")
    return suffix[1:], [(path, relative) for relative, path in sorted(files.items())]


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

    def import_model(self, source: str | Path) -> dict:
        source_path = Path(source).expanduser().resolve()
        if not source_path.is_file() or source_path.stat().st_size == 0:
            raise FileNotFoundError(f"Model asset is missing or empty: {source_path}")
        model_format, bundle = _model_bundle(source_path)
        digest = hashlib.sha256()
        bundle_metadata = []
        for path, relative in bundle:
            file_hash = file_sha256(path)
            digest.update(relative.encode("utf-8"))
            digest.update(file_hash.encode("ascii"))
            bundle_metadata.append({"path": relative, "sha256": file_hash, "size": path.stat().st_size})
        bundle_hash = digest.hexdigest()
        generation = {
            "format": model_format,
            "root_file": source_path.name,
            "bundle_files": bundle_metadata,
        }
        request_data = {
            "source_sha256": bundle_hash,
            "source_name": source_path.name,
            "asset_type": "model",
            "provider": "user-import",
            "model": None,
            "generation": generation,
        }
        identity = json.dumps(request_data, sort_keys=True, separators=(",", ":"))
        request_hash = hashlib.sha256(identity.encode()).hexdigest()
        cached = self.store.cached_asset(self.project_id, request_hash)
        if cached and self.validate_record(cached):
            self.store.record_asset_cached(self.project_id, cached["asset_id"], request_hash)
            return {**cached, "cached": True}

        destination_dir = self.asset_dir / "model" / bundle_hash[:24]
        destination_dir.mkdir(parents=True, exist_ok=True)
        for path, relative in bundle:
            destination = destination_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_file() and file_sha256(destination) == file_sha256(path):
                continue
            shutil.copy2(path, destination)
        main_path = destination_dir / source_path.name
        record = {
            "asset_id": uuid4().hex,
            "asset_type": "model",
            "scene_id": None,
            "file_path": str(main_path),
            "mime_type": mimetypes.guess_type(main_path.name)[0] or "application/octet-stream",
            "file_size": main_path.stat().st_size,
            "sha256": file_sha256(main_path),
            "provider": "user-import",
            "model": None,
            "generation": request_data,
            "duration_seconds": None,
        }
        self.store.begin_asset_job(
            self.project_id, request_hash, "user-import", None, request_data
        )
        self.store.complete_asset_job(self.project_id, request_hash, record)
        return {**record, "request_hash": request_hash, "status": "completed", "cached": False}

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
            valid_main = (
                path.is_file()
                and path.stat().st_size == record["file_size"]
                and file_sha256(path) == record["sha256"]
            )
            if not valid_main:
                return False
            generation = record.get("generation", {}).get("generation", {})
            for bundled in generation.get("bundle_files", []):
                relative = Path(bundled["path"])
                if relative.is_absolute() or ".." in relative.parts:
                    return False
                bundled_path = path.parent / relative
                if (
                    not bundled_path.is_file()
                    or bundled_path.stat().st_size != bundled["size"]
                    or file_sha256(bundled_path) != bundled["sha256"]
                ):
                    return False
            return True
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
