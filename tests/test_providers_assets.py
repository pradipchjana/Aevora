import json
import struct
import subprocess
import wave
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from videoforge import VideoForge
from videoforge.assets import AssetManager
from videoforge.assets.manager import TransientProviderError
from videoforge.core.persistence import ProjectStore
from videoforge.providers.base import MediaResult, ProviderCapabilities
from videoforge.providers.image.base import ImageRequest
from videoforge.providers.image.local import LocalImageProvider
from videoforge.providers.registry import ProviderRegistry
from videoforge.providers.tts.base import TTSRequest
from videoforge.providers.tts.local import MacSayTTSProvider


class FakeProvider:
    provider_id = "fake-local"
    model = "fake-model"
    capabilities = ProviderCapabilities("tts", True, True, options=("text",))

    def __init__(self):
        self.calls = 0

    def check(self):
        return {"available": True}

    def generate(self, request, output_path):
        self.calls += 1
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with wave.open(output_path, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(10)
            audio.writeframes(b"\x00\x00" * 10)
        return MediaResult(output_path, "audio/wav", 1.25, {"voice": request.voice})


def setup_project(tmp_path):
    store = ProjectStore(tmp_path / ".videoforge/runtime.sqlite3")
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    store.create_project("p1", project_dir, "test")
    return store, project_dir, AssetManager(store, "p1", project_dir)


def test_registry_discovers_and_selects_providers():
    registry = ProviderRegistry()
    provider = FakeProvider()
    registry.register(provider)
    assert registry.get("tts", "fake-local") is provider
    assert registry.list() == [provider]
    with pytest.raises(KeyError, match="Unknown image provider"):
        registry.get("image", "missing")


def test_unavailable_image_provider_fails_clearly_and_persists_job(tmp_path):
    store, project_dir, manager = setup_project(tmp_path)
    provider = LocalImageProvider()
    assert provider.check()["available"] is False
    with pytest.raises(RuntimeError, match="No supported local image-generation"):
        manager.generate("image", provider, ImageRequest("texture"))
    with store._connect() as db:
        row = db.execute("SELECT status,error FROM asset_jobs").fetchone()
    assert row["status"] == "failed"
    assert "No supported local image-generation" in row["error"]
    assert not (project_dir / "assets" / "image").exists()


def test_asset_generation_reuses_matching_valid_asset_and_invalidates_changes(tmp_path):
    store, _, manager = setup_project(tmp_path)
    provider = FakeProvider()
    request = TTSRequest("hello", voice="voice-a")
    first = manager.generate("narration", provider, request, scene_id="s1")
    again = manager.generate("narration", provider, request, scene_id="s2")
    assert first["asset_id"] == again["asset_id"]
    assert again["cached"] is True
    assert provider.calls == 1
    assert first["scene_id"] == "s1"
    assert manager.validate_all()[0]["valid"] is True

    changed = manager.generate("narration", provider, TTSRequest("hello", voice="voice-b"))
    assert changed["asset_id"] != first["asset_id"]
    assert provider.calls == 2
    Path(first["file_path"]).write_bytes(b"tampered")
    assert manager.validate_record(first) is False
    assert len(store.assets("p1")) == 2


def test_asset_job_records_provider_failure(tmp_path):
    store, _, manager = setup_project(tmp_path)

    class Broken(FakeProvider):
        def generate(self, request, output_path):
            raise RuntimeError("backend unavailable")

    with pytest.raises(RuntimeError, match="backend unavailable"):
        manager.generate("narration", Broken(), TTSRequest("hello"))
    with store._connect() as db:
        row = db.execute("SELECT status,error,retry_count FROM asset_jobs").fetchone()
    assert row["status"] == "failed"
    assert "backend unavailable" in row["error"]
    assert row["retry_count"] == 1


def test_asset_manager_retries_only_transient_provider_errors(tmp_path):
    _, _, manager = setup_project(tmp_path)

    class Flaky(FakeProvider):
        def generate(self, request, output_path):
            self.calls += 1
            if self.calls == 1:
                raise TransientProviderError("temporarily busy")
            return super().generate(request, output_path)

    provider = Flaky()
    result = manager.generate("narration", provider, TTSRequest("retry me"), max_retries=1)
    assert result["status"] == "completed"
    assert provider.calls == 3  # one failed attempt, then FakeProvider increments on success


def test_imported_music_is_persisted_with_duration(tmp_path):
    store, _, manager = setup_project(tmp_path)
    source = tmp_path / "source.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8000)
    asset = manager.import_file(source, "music")
    assert asset["duration_seconds"] == 1.0
    assert store.assets("p1", "music")[0]["provider"] == "user-import"


def test_macos_tts_adapter_validates_output_and_reports_duration(monkeypatch, tmp_path):
    provider = MacSayTTSProvider(say="say", afconvert="afconvert")
    monkeypatch.setattr(provider, "voices", lambda: [{"name": "Voice", "language": "en_US"}])

    def run(args, **kwargs):
        if args[0] == "say":
            Path(args[6]).write_bytes(b"aiff" * 2000)
        else:
            with wave.open(args[-1], "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(22050)
                audio.writeframes(b"\x00\x00" * 22050)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    output = tmp_path / "speech.wav"
    result = provider.generate(TTSRequest("hello world", voice="Voice"), str(output))
    assert output.is_file()
    assert result.duration_seconds == 1.0
    assert result.metadata["voice"] == "Voice"


def test_scene_narration_is_ordered_and_offered_to_compositor(monkeypatch, tmp_path):
    forge = VideoForge(output_dir=tmp_path)
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    forge.store.create_project("project", project_dir, "test")
    forge.provider_registry.register(FakeProvider())
    (project_dir / "providers.json").write_text(
        json.dumps({"providers": {"tts": {"provider": "fake-local"}}})
    )
    manifest = {
        "fps": 1,
        "scenes": [
            {"id": "one", "duration_seconds": 1, "narration": "First."},
            {"id": "two", "duration_seconds": 1, "narration": "Second."},
        ],
    }
    (project_dir / "scene_manifest.json").write_text(json.dumps(manifest))
    frames = project_dir / "scenes/one/frames"
    frames.mkdir(parents=True)
    raw = b"\x00" + b"\x10\x20\x30"
    chunk = lambda kind, data: (
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    )
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    (frames / "frame_000000.png").write_bytes(png)
    frames_two = project_dir / "scenes/two/frames"
    frames_two.mkdir(parents=True)
    (frames_two / "frame_000000.png").write_bytes(png)

    video = forge.open("project")
    narration = video.generate_narration()
    assert [item["scene_id"] for item in narration["segments"]] == ["one", "two"]
    assert narration["combined"]["duration_seconds"] == 2.0
    observed = {}

    class FakeCompositor:
        def compose(self, timeline, output, config):
            observed["narration"] = config.narration
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"fake video")
            return {
                "duration": 2,
                "fps": 1,
                "resolution": [1, 1],
                "sha256": __import__("hashlib").sha256(output.read_bytes()).hexdigest(),
            }

    monkeypatch.setattr("videoforge.sdk.Compositor", FakeCompositor)
    video.compose()
    assert observed["narration"] == narration["combined"]["file_path"]


def test_mac_tts_rejects_missing_voice(monkeypatch):
    provider = MacSayTTSProvider(say="say", afconvert="afconvert")
    monkeypatch.setattr(provider, "voices", lambda: [{"name": "One", "language": "en_US"}])
    with pytest.raises(ValueError, match="not installed"):
        provider.generate(TTSRequest("hello", voice="Missing"), "/tmp/should-not-exist.wav")
