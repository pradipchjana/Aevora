import json
import struct
import subprocess
import wave
import zlib
from pathlib import Path

import pytest

from aevora import Aevora
from aevora.evaluator.models import Check, EvaluationResult, Failure
from aevora.evaluator.policies import EvaluationPolicy
from aevora.evaluator.repair import RepairPlanner
from aevora.evaluator.scoring import score_checks
from aevora.evaluator.service import EvaluatorService
from aevora.evaluator.validators.audio import inspect_audio
from aevora.evaluator.validators.frames import validate_scene_frames
from aevora.evaluator.validators.png import inspect_frame
from aevora.evaluator.validators.video import validate_video


def write_png(path: Path, color: tuple[int, int, int], width: int = 16, height: int = 16):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    row = b"\0" + bytes(color) * width
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def make_project(tmp_path, frame_colors=((255, 255, 255), (0, 0, 0))):
    forge = Aevora(output_dir=tmp_path)
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    forge.store.create_project("p1", project_dir, "evaluation fixture")
    render = {
        "schemaVersion": "1.0",
        "sceneId": "scene_01",
        "duration": len(frame_colors) / 2,
        "fps": 2,
        "resolution": {"width": 16, "height": 16},
        "objects": [{"id": "sphere", "type": "sphere"}],
        "lights": [{"type": "ambient", "intensity": 1}],
    }
    manifest = {
        "project_title": "test",
        "fps": 2,
        "scenes": [
            {
                "id": "scene_01",
                "title": "Scene",
                "duration_seconds": len(frame_colors) / 2,
                "narration": "",
                "visual_description": "A sphere",
                "render": render,
            }
        ],
    }
    (project_dir / "scene_manifest.json").write_text(json.dumps(manifest))
    for index, color in enumerate(frame_colors):
        write_png(project_dir / f"scenes/scene_01/frames/frame_{index:06d}.png", color)
    return forge, forge.open("p1"), project_dir


def test_frame_integrity_dimensions_and_black_detection(tmp_path):
    black = tmp_path / "black.png"
    write_png(black, (0, 0, 0))
    report = inspect_frame(black, (16, 16))
    assert report["nearly_black"] is True
    assert report["dark_pixel_fraction"] == 1
    with pytest.raises(ValueError, match="dimensions"):
        inspect_frame(black, (8, 8))
    black.write_bytes(b"not a png")
    with pytest.raises(ValueError, match="signature"):
        inspect_frame(black)


def test_scene_frame_validator_detects_gaps_and_black_frames(tmp_path):
    policy = EvaluationPolicy()
    write_png(tmp_path / "scenes/a/frames/frame_000000.png", (0, 0, 0))
    write_png(tmp_path / "scenes/a/frames/frame_000002.png", (255, 255, 255))
    checks = validate_scene_frames(tmp_path, "a", (16, 16), policy)
    assert any(check.name.endswith(".black") and not check.passed for check in checks)
    assert any(check.name.endswith("frame_sequence") and not check.passed for check in checks)


def test_audio_integrity_silence_clipping_and_alignment(tmp_path):
    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 16000)
    checks = inspect_audio(path, EvaluationPolicy(), expected_duration=3)
    assert next(check for check in checks if check.name == "audio.silence").passed is False
    assert (
        next(check for check in checks if check.name == "audio.duration_alignment").passed is False
    )


def test_scoring_keeps_critical_failures_fatal():
    score, status = score_checks([Check("nice", True), Check("critical", False, "critical")], 50)
    assert score == 40
    assert status == "failed"
    assert score_checks([Check("warn", False, "low")], 90) == (95, "warning")


def test_repair_planner_only_permits_scoped_deterministic_repairs():
    failure = {
        "failure_id": "f1",
        "category": "rendering_error",
        "severity": "critical",
        "description": "missing frame",
        "evidence": {},
        "scene_id": "s1",
        "asset_id": None,
        "suggested_action": "rerender_scene",
        "automatic": True,
    }
    result = EvaluationResult(
        "e1",
        "p1",
        "h",
        "failed",
        0,
        [],
        [Failure(**failure)],
    )
    action = RepairPlanner().plan(result)[0]
    assert action.action == "rerender_scene" and action.permitted


def test_repair_planner_deduplicates_same_scene_action():
    failures = [
        Failure(
            f"f{index}",
            "rendering_error",
            "high",
            "bad frame",
            {},
            "scene_01",
            None,
            "rerender_scene",
            True,
        )
        for index in range(2)
    ]
    result = EvaluationResult("e", "p", "h", "needs_repair", 40, [], failures)
    assert len(RepairPlanner().plan(result)) == 1


def test_evaluation_persists_and_caches_until_inputs_change(tmp_path):
    _, project, project_dir = make_project(tmp_path, ((255, 255, 255),))
    evaluator = EvaluatorService(project)
    first = evaluator.evaluate(include_assets=False)
    second = evaluator.evaluate(include_assets=False)
    assert first.status == "pass"
    assert second.cached is True
    assert len(project.store.evaluations("p1")) == 1
    write_png(project_dir / "scenes/scene_01/frames/frame_000000.png", (0, 0, 0))
    changed = evaluator.evaluate(include_assets=False)
    assert changed.cached is False
    assert changed.status == "needs_repair"


@pytest.mark.asyncio
async def test_repair_rerenders_only_the_affected_scene_and_verifies_again(tmp_path, monkeypatch):
    _, project, project_dir = make_project(tmp_path)
    evaluator = EvaluatorService(
        project, EvaluationPolicy(max_repair_attempts=2, per_scene_attempts=1)
    )
    calls = []

    async def fake_render(scene_id=None, frame_range=None, force=False):
        calls.append((scene_id, force))
        write_png(project_dir / f"scenes/{scene_id}/frames/frame_000001.png", (255, 255, 255))
        return []

    monkeypatch.setattr(project, "render", fake_render)
    result, repairs = await evaluator.repair()
    assert calls == [("scene_01", True)]
    assert repairs[0]["status"] == "completed"
    assert result.status == "pass"
    assert project.store.repairs("p1")[0]["status"] == "completed"


def test_video_validation_reports_missing_ffprobe(tmp_path, monkeypatch):
    monkeypatch.setattr("aevora.evaluator.validators.video.shutil.which", lambda _: None)
    output = tmp_path / "present.mp4"
    output.write_bytes(b"not used by mock")
    checks, _ = validate_video(output)
    assert checks[0].passed is False
    assert checks[0].category == "infrastructure_error"


def test_video_validation_checks_integrated_loudness_and_true_peak(tmp_path, monkeypatch):
    output = tmp_path / "video.mp4"
    output.write_bytes(b"mp4")
    monkeypatch.setattr(
        "aevora.evaluator.validators.video.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )

    def run(command, **kwargs):
        if command[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps({
                    "format": {"duration": "2"},
                    "streams": [
                        {"codec_type": "video", "width": 720, "height": 1280, "r_frame_rate": "30/1"},
                        {"codec_type": "audio", "duration": "2"},
                    ],
                }),
                stderr="",
            )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("aevora.evaluator.validators.video.subprocess.run", run)
    monkeypatch.setattr(
        "aevora.compositor.ffmpeg.FFmpeg.measure_loudness",
        lambda *_args, **_kwargs: {
            "integrated_lufs": -16.5,
            "true_peak_dbtp": -0.5,
            "loudness_range_lu": 8.0,
        },
    )
    checks, _ = validate_video(
        output,
        loudness_target_lufs=-16,
        loudness_tolerance_lu=2,
        true_peak_limit_dbtp=-1,
    )
    assert next(check for check in checks if check.name == "audio.integrated_loudness").passed
    assert not next(check for check in checks if check.name == "audio.true_peak").passed


def test_manifest_schema_and_asset_hash_mismatch_are_reported(tmp_path):
    _, project, project_dir = make_project(tmp_path, ((255, 255, 255),))
    (project_dir / "scene_manifest.json").write_text('{"scenes": [{"id": "broken"}]}')
    result = EvaluatorService(project).evaluate(force=True)
    assert any(check.name == "manifest_schema" and not check.passed for check in result.checks)

    (project_dir / "scene_manifest.json").write_text(
        json.dumps(
            {
                "project_title": "test",
                "fps": 2,
                "scenes": [
                    {
                        "id": "scene_01",
                        "title": "Scene",
                        "duration_seconds": 0.5,
                        "narration": "",
                        "visual_description": "A sphere",
                        "render": {
                            "schemaVersion": "1.0",
                            "sceneId": "scene_01",
                            "duration": 0.5,
                            "fps": 2,
                            "resolution": {"width": 16, "height": 16},
                            "objects": [{"id": "sphere", "type": "sphere"}],
                            "lights": [{"type": "ambient", "intensity": 1}],
                        },
                    }
                ],
            }
        )
    )
    asset = project.assets.import_file(
        project_dir / "scenes/scene_01/frames/frame_000000.png", "image"
    )
    Path(asset["file_path"]).write_bytes(b"changed")
    changed = EvaluatorService(project).evaluate(force=True)
    assert any(check.name == f"asset.{asset['asset_id']}.integrity" for check in changed.checks)


def test_video_validation_checks_streams_and_fps_with_mocked_ffprobe(tmp_path, monkeypatch):
    output = tmp_path / "video.mp4"
    output.write_bytes(b"synthetic")
    monkeypatch.setattr(
        "aevora.evaluator.validators.video.shutil.which", lambda name: "/ffprobe"
    )

    def run(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            0,
            json.dumps(
                {
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 1920,
                            "height": 1080,
                            "r_frame_rate": "30/1",
                            "duration": "2.0",
                        }
                    ],
                    "format": {"duration": "2.0"},
                }
            ),
            "",
        )

    monkeypatch.setattr("aevora.evaluator.validators.video.subprocess.run", run)
    checks, info = validate_video(
        output,
        expected_resolution=(1920, 1080),
        expected_fps=30,
        expected_duration=2.0,
        expect_audio=False,
    )
    assert info["duration"] == 2
    assert all(check.passed for check in checks)


@pytest.mark.asyncio
async def test_repair_resume_retries_pending_action_and_attempt_limit_blocks_next(
    tmp_path, monkeypatch
):
    _, project, project_dir = make_project(tmp_path)
    service = EvaluatorService(
        project, EvaluationPolicy(max_repair_attempts=2, per_scene_attempts=1)
    )
    initial = service.evaluate()
    from aevora.evaluator.repair import RepairPlanner

    action = RepairPlanner().plan(initial)[0]
    project.store.begin_repair(
        "interrupted",
        "p1",
        initial.evaluation_id,
        action.failure_id,
        action.action,
        action.scene_id,
        action.asset_id,
        1,
        initial.input_hash,
        "resume interrupted render",
    )
    project.store.finish_repair("interrupted", "p1", "pending")
    calls = []

    async def fake_render(scene_id=None, frame_range=None, force=False):
        calls.append((scene_id, force))
        write_png(project_dir / f"scenes/{scene_id}/frames/frame_000001.png", (255, 255, 255))
        return []

    monkeypatch.setattr(project, "render", fake_render)
    result, repairs = await service.repair(resume=True)
    assert calls == [("scene_01", True)]
    assert repairs[0]["repair_id"] == "interrupted"
    assert result.status == "pass"


@pytest.mark.asyncio
async def test_scene_repair_attempt_limit_prevents_repeated_render(tmp_path, monkeypatch):
    _, project, _ = make_project(tmp_path)
    service = EvaluatorService(
        project, EvaluationPolicy(max_repair_attempts=3, per_scene_attempts=1)
    )
    calls = []

    async def fake_render(scene_id=None, frame_range=None, force=False):
        calls.append(scene_id)
        raise RuntimeError("render unavailable")

    monkeypatch.setattr(project, "render", fake_render)
    _, first = await service.repair()
    _, second = await service.repair()
    assert calls == ["scene_01"]
    assert first[0]["status"] == "failed"
    assert second[0]["status"] == "limit_reached"
