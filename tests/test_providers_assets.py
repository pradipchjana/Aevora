import json
import struct
import subprocess
import sys
import wave
import zlib
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from aevora import Aevora
from aevora.assets import AssetManager
from aevora.assets.manager import TransientProviderError
from aevora.compositor.service import resolve_composition_output
from aevora.core.persistence import ProjectStore
from aevora.providers.base import MediaResult, ProviderCapabilities
from aevora.providers.image.base import ImageRequest
from aevora.providers.image.local import LocalImageProvider
from aevora.providers.music.base import MusicRequest
from aevora.providers.registry import ProviderRegistry
from aevora.providers.tts.base import TTSRequest
from aevora.providers.tts.kokoro import KokoroTTSProvider
from aevora.providers.tts.local import MacSayTTSProvider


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
    store = ProjectStore(tmp_path / ".aevora/runtime.sqlite3")
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    store.create_project("p1", project_dir, "test")
    return store, project_dir, AssetManager(store, "p1", project_dir)


def test_composition_output_accepts_project_prefixed_relative_path(tmp_path, monkeypatch):
    project_dir = tmp_path / "workspace" / "project"
    project_dir.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    expected = project_dir / "output" / "final.mp4"
    assert (
        resolve_composition_output(
            project_dir,
            "workspace/project/output/final.mp4",
        )
        == expected
    )
    assert resolve_composition_output(project_dir, "output/final.mp4") == expected


def test_registry_discovers_and_selects_providers():
    registry = ProviderRegistry()
    provider = FakeProvider()
    registry.register(provider)
    assert registry.get("tts", "fake-local") is provider
    assert registry.list() == [provider]
    with pytest.raises(KeyError, match="Unknown image provider"):
        registry.get("image", "missing")


def test_registered_music_providers_include_import_and_procedural_options(tmp_path):
    forge = Aevora(output_dir=tmp_path)
    music_providers = [
        provider
        for provider in forge.provider_registry.list()
        if provider.capabilities.modality == "music"
    ]
    assert [provider.provider_id for provider in music_providers] == ["local", "procedural"]
    assert music_providers[0].capabilities.import_supported
    assert not music_providers[0].capabilities.generation
    assert music_providers[1].capabilities.generation


def test_procedural_music_generates_and_reuses_project_asset(tmp_path):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "procedural-music-project"
    project_dir.mkdir()
    forge.store.create_project("procedural-music-project", project_dir, "music test")
    project = forge.open("procedural-music-project")
    request = MusicRequest(
        "soft underwater background music",
        0.25,
        mood="calm",
        seed=7,
    )

    first = project.generate_music(request)
    second = project.generate_music(request)

    assert first["provider"] == "procedural"
    assert first["mime_type"] == "audio/wav"
    assert first["duration_seconds"] == pytest.approx(0.25, abs=1 / 24000)
    assert first["cached"] is False
    assert second["cached"] is True
    with wave.open(first["file_path"], "rb") as audio:
        assert audio.getnchannels() == 2
        assert audio.getframerate() == 24000
        assert any(audio.readframes(audio.getnframes()))


def test_kokoro_provider_generates_hindi_wav_with_selected_voice(monkeypatch, tmp_path):
    provider = KokoroTTSProvider()
    monkeypatch.setattr(provider, "check", lambda: {"available": True})
    observed = {}

    class FakePipeline:
        def __init__(self, *, lang_code):
            observed["lang_code"] = lang_code

        def __call__(self, text, *, voice, speed):
            observed.update(text=text, voice=voice, speed=speed)
            return iter([("नमस्ते", "namaste", [0.25, -0.25])])

    class FakeWaveform(list):
        @property
        def size(self):
            return len(self)

    numpy = ModuleType("numpy")
    numpy.asarray = lambda values, dtype: list(values)

    def concatenate(chunks):
        return FakeWaveform(value for chunk in chunks for value in chunk)

    numpy.concatenate = concatenate
    numpy.float32 = "float32"
    soundfile = ModuleType("soundfile")

    def write(path, data, sample_rate, subtype):
        assert sample_rate == 24000
        assert subtype == "PCM_16"
        with wave.open(path, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(sample_rate)
            audio.writeframes(struct.pack("<2h", *(round(value * 32767) for value in data)))

    soundfile.write = write
    kokoro = ModuleType("kokoro")
    kokoro.KPipeline = FakePipeline
    monkeypatch.setitem(sys.modules, "numpy", numpy)
    monkeypatch.setitem(sys.modules, "soundfile", soundfile)
    monkeypatch.setitem(sys.modules, "kokoro", kokoro)
    target = tmp_path / "kokoro.wav"
    result = provider.generate(
        TTSRequest("नमस्ते", voice="hf_beta", language="hi", sample_rate=24000),
        str(target),
    )
    assert result.duration_seconds > 0
    assert result.metadata["sample_rate"] == 24000
    assert observed == {
        "lang_code": "h",
        "text": "नमस्ते",
        "voice": "hf_beta",
        "speed": 1.0,
    }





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


def test_model_import_copies_validated_gltf_bundle_and_detects_changes(tmp_path):
    _, _, manager = setup_project(tmp_path)
    source_dir = tmp_path / "source-model"
    (source_dir / "textures").mkdir(parents=True)
    (source_dir / "buffers").mkdir()
    main = source_dir / "ship.gltf"
    main.write_text(
        json.dumps({
            "asset": {"version": "2.0"},
            "buffers": [{"uri": "buffers/mesh.bin"}],
            "images": [{"uri": "textures/albedo.png"}],
        }),
        encoding="utf-8",
    )
    (source_dir / "buffers" / "mesh.bin").write_bytes(b"geometry")
    (source_dir / "textures" / "albedo.png").write_bytes(b"texture")

    imported = manager.import_model(main)
    cached = manager.import_model(main)

    assert imported["asset_type"] == "model"
    assert imported["generation"]["generation"]["format"] == "gltf"
    assert (Path(imported["file_path"]).parent / "buffers" / "mesh.bin").is_file()
    assert cached["asset_id"] == imported["asset_id"]
    assert cached["cached"] is True
    assert manager.validate_record(imported)

    (Path(imported["file_path"]).parent / "textures" / "albedo.png").write_bytes(b"changed")
    assert manager.validate_record(imported) is False
    assert len(manager.validate_all()) == 1
    assert manager.validate_all()[0]["valid"] is False


def test_model_import_rejects_traversal_and_invalid_glb(tmp_path):
    _, _, manager = setup_project(tmp_path)
    source_dir = tmp_path / "unsafe-model"
    source_dir.mkdir()
    gltf = source_dir / "unsafe.gltf"
    gltf.write_text(
        json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": "../outside.bin"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unsafe path"):
        manager.import_model(gltf)

    invalid_glb = source_dir / "broken.glb"
    invalid_glb.write_bytes(b"not a glb file")
    with pytest.raises(ValueError, match="truncated"):
        manager.import_model(invalid_glb)


def test_sound_effect_import_retains_timeline_and_volume_metadata(tmp_path):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    forge.store.create_project("p1", project_dir, "effect test")
    source = tmp_path / "bubble.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(b"\x01\x00" * 24000)

    asset = forge.open("p1").import_sound_effect(
        source,
        start_seconds=12.4,
        volume=0.6,
    )
    record = forge.store.assets("p1", "sound_effect")[0]
    metadata = record["generation"]["generation"]
    assert asset["duration_seconds"] == 1.0
    assert metadata["timeline_start"] == 12.4
    assert metadata["volume"] == 0.6
    assert AssetManager.validate_record(record)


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
    forge = Aevora(output_dir=tmp_path)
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

    monkeypatch.setattr("aevora.compositor.service.Compositor", FakeCompositor)
    video.compose()
    assert observed["narration"] == narration["combined"]["file_path"]


def test_kokoro_provider_uses_native_24khz_output_in_project_generation(tmp_path):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "kokoro-project"
    project_dir.mkdir()
    forge.store.create_project("kokoro-project", project_dir, "Kokoro TTS test")
    (project_dir / "scene_manifest.json").write_text(
        json.dumps(
            {
                "scenes": [
                    {
                        "id": "scene_01",
                        "duration_seconds": 1,
                        "narration": "नमस्ते",
                    }
                ]
            }
        )
    )

    class KokoroProvider(FakeProvider):
        provider_id = "kokoro"
        model = "hexgrad/Kokoro-82M"

        def generate(self, request, output_path):
            self.request = request
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            with wave.open(output_path, "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(24000)
                audio.writeframes(b"\x01\x00" * 24000)
            return MediaResult(output_path, "audio/wav", 1, {"voice": request.voice})

    provider = KokoroProvider()
    forge.provider_registry.register(provider)
    forge.open("kokoro-project").generate_narration()
    assert provider.request.sample_rate == 24000


def test_mac_tts_rejects_missing_voice(monkeypatch):
    provider = MacSayTTSProvider(say="say", afconvert="afconvert")
    monkeypatch.setattr(provider, "voices", lambda: [{"name": "One", "language": "en_US"}])
    with pytest.raises(ValueError, match="not installed"):
        provider.generate(TTSRequest("hello", voice="Missing"), "/tmp/should-not-exist.wav")
