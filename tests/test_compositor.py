import hashlib
import json
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from videoforge import VideoForge
from videoforge.compositor import ComposeConfig, Compositor
from videoforge.compositor.pipeline import scene_timeline


def write_png(path: Path, width=16, height=16, color=(20, 40, 90)):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    row = b"\0" + bytes(color) * width
    raw = row * height
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def project(tmp_path, counts=(2, 3), fps=2):
    scenes = []
    for n, count in enumerate(counts):
        sid = f"scene_{n}"
        for i in range(count):
            write_png(tmp_path / "scenes" / sid / "frames" / f"frame_{i:06d}.png")
        scenes.append(
            {
                "id": sid,
                "duration_seconds": count / fps,
                "fps": fps,
                "resolution": {"width": 16, "height": 16},
            }
        )
    manifest = {"fps": fps, "scenes": scenes}
    (tmp_path / "scene_manifest.json").write_text(json.dumps(manifest))
    return manifest


def test_timeline_preserves_manifest_order_and_duration(tmp_path):
    manifest = project(tmp_path)
    timeline = scene_timeline(tmp_path, manifest)
    assert [s["scene_id"] for s in timeline] == ["scene_0", "scene_1"]
    assert [s["position"] for s in timeline] == [0, 1]
    assert sum(s["duration"] for s in timeline) == 2.5


def test_missing_and_bad_frame_sequence_fail(tmp_path):
    manifest = project(tmp_path, (3,))
    (tmp_path / "scenes/scene_0/frames/frame_000001.png").unlink()
    with pytest.raises(ValueError, match="Missing frame"):
        scene_timeline(tmp_path, manifest)


def test_resolution_mismatch_fails(tmp_path):
    manifest = project(tmp_path, (2,))
    write_png(tmp_path / "scenes/scene_0/frames/frame_000001.png", 20, 16)
    with pytest.raises(ValueError, match="resolution mismatch"):
        scene_timeline(tmp_path, manifest)


def test_ffmpeg_unavailable_is_actionable(tmp_path):
    class Missing:
        def check(self):
            raise RuntimeError("FFmpeg missing")

    with pytest.raises(RuntimeError, match="FFmpeg missing"):
        Compositor(Missing()).compose(
            scene_timeline(tmp_path, project(tmp_path, (1,))), tmp_path / "x.mp4", ComposeConfig()
        )


def test_fps_transitions_and_optional_audio_command(tmp_path):
    manifest = project(tmp_path, (2, 2), fps=2)
    narration = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    narration.write_bytes(b"audio")
    music.write_bytes(b"audio")

    class FakeFFmpeg:
        args = None

        def check(self):
            return "ffmpeg test"

        def run(self, args):
            self.args = args
            Path(args[-1]).write_bytes(b"mp4")

        def probe(self, path):
            return {
                "duration": 2.0,
                "fps": "24/1",
                "resolution": [32, 32],
                "codec": "h264",
                "pixel_format": "yuv420p",
            }

    fake = FakeFFmpeg()
    timeline = scene_timeline(tmp_path, manifest)
    Compositor(fake).compose(
        timeline,
        tmp_path / "final.mp4",
        ComposeConfig(
            fps=24,
            width=32,
            height=32,
            transition="crossfade",
            narration=str(narration),
            music=str(music),
            audio_fade_in=0.2,
        ),
    )
    command = " ".join(fake.args)
    assert "xfade" in command
    assert "-stream_loop -1" in command
    assert "afade=t=in" in command
    assert "-r 24" in command


def test_composition_failure_resume_and_changed_inputs(monkeypatch, tmp_path):
    forge = VideoForge(output_dir=tmp_path)
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    forge.store.create_project("project", project_dir, "test")
    project(project_dir, (1,), fps=2)
    attempts = []

    class FakeCompositor:
        def compose(self, timeline, output, config):
            attempts.append((timeline, config))
            if len(attempts) == 1:
                raise RuntimeError("synthetic encode failure")
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"mock mp4")
            return {
                "duration": 0.5,
                "fps": 2,
                "resolution": [16, 16],
                "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            }

    monkeypatch.setattr("videoforge.sdk.Compositor", FakeCompositor)
    video = forge.open("project")
    with pytest.raises(RuntimeError, match="synthetic"):
        video.compose()
    failed = forge.store.composition("project")
    assert failed["status"] == "failed"
    assert video.compose(resume=True)["status"] == "completed"
    assert len(attempts) == 2
    assert video.compose(resume=True)["status"] == "cached"
    write_png(project_dir / "scenes/scene_0/frames/frame_000000.png", color=(1, 2, 3))
    assert video.compose(resume=True)["status"] == "completed"
    assert len(attempts) == 3


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg/ffprobe not installed"
)
def test_real_ffmpeg_composition(tmp_path):
    manifest = project(tmp_path, (2, 2), fps=2)
    output = tmp_path / "final.mp4"
    result = Compositor().compose(
        scene_timeline(tmp_path, manifest), output, ComposeConfig(fps=2, crf=30)
    )
    assert output.is_file() and output.stat().st_size > 0
    assert result["resolution"] == [16, 16]
    assert abs(result["duration"] - 2) < 0.6
