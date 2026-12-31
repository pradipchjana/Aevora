from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from aevora.assets.manager import AssetManager, file_sha256
from aevora.evaluator.models import Check, EvaluationResult, Failure
from aevora.evaluator.policies import EvaluationPolicy
from aevora.evaluator.repair import RepairPlanner
from aevora.evaluator.scoring import score_checks
from aevora.evaluator.validators.assets import validate_assets
from aevora.evaluator.validators.audio import inspect_audio
from aevora.evaluator.validators.frames import validate_scene_frames
from aevora.evaluator.validators.scene import validate_manifest
from aevora.evaluator.validators.video import validate_video


class EvaluatorService:
    def __init__(self, project, policy: EvaluationPolicy | None = None, vision=None):
        self.project = project
        self.store = project.store
        self.project_id = project.project_id
        self.project_dir = project.project_dir
        self.policy = policy or EvaluationPolicy()
        self.vision = vision

    def _input_hash(
        self,
        scene_id: str | None,
        include_assets: bool,
        include_video: bool,
        include_scenes: bool = True,
    ) -> str:
        manifest = self.project_dir / "scene_manifest.json"
        sources = {
            "scene_id": scene_id,
            "assets": include_assets,
            "video": include_video,
            "scenes": include_scenes,
            "manifest": file_sha256(manifest) if manifest.is_file() else "missing",
            "policy": asdict(self.policy),
        }
        if not include_scenes:
            frame_dirs = []
        elif scene_id:
            frame_dirs = [self.project_dir / "scenes" / scene_id / "frames"]
        else:
            try:
                raw = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
            except (json.JSONDecodeError, OSError):
                raw = {}
            scenes = raw.get("scenes", []) if isinstance(raw, dict) else []
            if not scenes and isinstance(raw, dict) and raw.get("sceneId"):
                scenes = [{"id": raw["sceneId"]}]
            frame_dirs = [
                self.project_dir / "scenes" / item.get("id", "") / "frames" for item in scenes
            ]
        sources["frames"] = {
            str(path): file_sha256(path)
            for directory in frame_dirs
            if directory.is_dir()
            for path in sorted(directory.glob("*.png"))
        }
        if include_scenes:
            scene_ids = [path.parent.name for path in frame_dirs]
            sources["scene_documents"] = {
                scene_id: file_sha256(self.project_dir / "scenes" / scene_id / "scene.json")
                for scene_id in scene_ids
                if (self.project_dir / "scenes" / scene_id / "scene.json").is_file()
            }
        if include_assets:
            sources["asset_hashes"] = [
                {
                    "asset_id": item["asset_id"],
                    "sha256": item["sha256"],
                    "valid": AssetManager.validate_record(item),
                }
                for item in self.store.assets(self.project_id)
                if not scene_id or item.get("scene_id") in {None, scene_id}
            ]
        if include_video:
            composition = self.store.composition(self.project_id)
            output_path = (
                Path(composition["output_path"])
                if composition
                else self.project_dir / "output/final.mp4"
            )
            sources["video_hash"] = file_sha256(output_path) if output_path.is_file() else "missing"
        return hashlib.sha256(
            json.dumps(sources, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def evaluate(
        self,
        scene_id: str | None = None,
        include_assets: bool = True,
        include_video: bool = False,
        force: bool = False,
        include_scenes: bool = True,
    ) -> EvaluationResult:
        input_hash = self._input_hash(scene_id, include_assets, include_video, include_scenes)
        cached = None if force else self.store.cached_evaluation(self.project_id, input_hash)
        if cached:
            return self._from_dict(cached["result"], cached=True)
        evaluation_id = uuid4().hex
        self.store.begin_evaluation(evaluation_id, self.project_id, input_hash)
        try:
            if include_scenes:
                checks, raw = validate_manifest(self.project_dir, scene_id)
                scene_records = self._scene_records(raw, scene_id)
            else:
                checks, raw, scene_records = [], {}, []
            render_status = {
                item["scene_id"]: item["status"]
                for item in self.store.status(self.project_id)["render_scenes"]
            }
            for scene in scene_records:
                render = scene.get("render") or scene
                resolution = render.get("resolution") or {}
                expected = (resolution.get("width"), resolution.get("height"))
                expected = expected if None not in expected else None
                sid = scene.get("id") or scene.get("sceneId")
                fps = int(render.get("fps", raw.get("fps", 30)))
                duration = float(render.get("duration", scene.get("duration_seconds", 0)))
                count = math.ceil(duration * fps) if fps > 0 and duration > 0 else None
                checks.extend(
                    validate_scene_frames(self.project_dir, sid, expected, self.policy, count)
                )
                if render_status.get(sid) == "failed":
                    checks.append(
                        Check(
                            f"{sid}.render_status",
                            False,
                            "critical",
                            "Persisted scene render is marked failed",
                            {"scene_id": sid},
                            category="rendering_error",
                            repair_action="rerender_scene",
                            automatic=True,
                        )
                    )
            if include_assets:
                records = self.store.assets(self.project_id)
                if scene_id:
                    records = [item for item in records if item.get("scene_id") in {None, scene_id}]
                checks.extend(validate_assets_for_records(self.project.assets, records))
                valid_narration = [
                    item
                    for item in records
                    if item["asset_type"] == "narration" and AssetManager.validate_record(item)
                ]
                for scene in scene_records:
                    sid = scene.get("id") or scene.get("sceneId")
                    if str(scene.get("narration", "")).strip() and not any(
                        item.get("scene_id") in {None, sid} for item in valid_narration
                    ):
                        checks.append(
                            Check(
                                f"{sid}.narration_present",
                                False,
                                "high",
                                "Scene narration has no valid generated audio asset",
                                {"scene_id": sid},
                                category="audio_issue",
                                repair_action="regenerate_narration",
                                automatic=True,
                            )
                        )
                duration = sum(
                    float(
                        scene.get(
                            "duration_seconds", (scene.get("render") or {}).get("duration", 0)
                        )
                    )
                    for scene in scene_records
                )
                for record in records:
                    if (
                        record["asset_type"] in {"narration", "music", "sound_effect"}
                        and Path(record["file_path"]).suffix.lower() == ".wav"
                    ):
                        audio_checks = inspect_audio(
                            Path(record["file_path"]),
                            self.policy,
                            duration if record.get("scene_id") is None and duration else None,
                        )
                        for check in audio_checks:
                            check.evidence.update(
                                {"asset_id": record["asset_id"], "scene_id": record.get("scene_id")}
                            )
                            if not check.passed and record["asset_type"] == "narration":
                                check.repair_action = "regenerate_narration"
                                check.automatic = True
                        checks.extend(audio_checks)
            if include_video:
                composition = self.store.composition(self.project_id)
                path = (
                    Path(composition["output_path"])
                    if composition
                    else self.project_dir / "output" / "final.mp4"
                )
                output = composition.get("output") if composition else None
                checks.extend(
                    validate_video(
                        path,
                        expected_resolution=tuple(output["resolution"])
                        if output and output.get("resolution")
                        else None,
                        expected_fps=output.get("fps") if output else None,
                        expected_duration=output.get("duration") if output else None,
                        expect_audio=bool(
                            composition
                            and composition.get("config", {}).get("narration")
                            or composition
                            and composition.get("config", {}).get("music")
                            or composition
                            and composition.get("config", {}).get("sound_effects")
                        ),
                        loudness_target_lufs=self.policy.audio_loudness_target_lufs,
                        loudness_tolerance_lu=self.policy.audio_loudness_tolerance_lu,
                        true_peak_limit_dbtp=self.policy.audio_true_peak_limit_dbtp,
                    )[0]
                )
            score, status = score_checks(checks, self.policy.pass_threshold)
            failures = [self._failure(check) for check in checks if not check.passed]
            result = EvaluationResult(
                evaluation_id,
                self.project_id,
                input_hash,
                status,
                score,
                checks,
                failures,
                datetime.now(UTC).isoformat(),
            )
            self.store.finish_evaluation(
                evaluation_id, self.project_id, status, score, result.to_dict()
            )
            return result
        except Exception as exc:
            self.store.fail_evaluation(
                evaluation_id, self.project_id, f"{type(exc).__name__}: {exc}"
            )
            raise

    async def evaluate_with_vision(
        self, scene_id: str | None = None, include_assets: bool = True, include_video: bool = False
    ) -> EvaluationResult:
        if self.vision is None:
            raise ValueError("No optional vision evaluator is configured")
        result = self.evaluate(scene_id, include_assets, include_video, force=True)
        try:
            capability = await self.vision.check()
            if not capability.get("available"):
                result.checks.append(
                    Check(
                        "vision.capability",
                        False,
                        "low",
                        capability.get("reason") or "Vision capability is unavailable",
                        {"capabilities": capability.get("capabilities", [])},
                        category="infrastructure_error",
                        automatic=False,
                    )
                )
            else:
                manifest = json.loads(
                    (self.project_dir / "scene_manifest.json").read_text(encoding="utf-8")
                )
                records = self._scene_records(manifest, scene_id)
                for scene in records:
                    sid = scene.get("id") or scene.get("sceneId")
                    frames_dir = self.project_dir / "scenes" / sid / "frames"
                    frames = sorted(frames_dir.glob("frame_*.png")) if frames_dir.is_dir() else []
                    if not frames:
                        continue
                    description = scene.get("visual_description", "")
                    try:
                        evidence = await self.vision.evaluate(frames[len(frames) // 2], description)
                        passed = bool(evidence.get("matches")) and bool(
                            evidence.get("action_visible", True)
                        )
                        result.checks.append(
                            Check(
                                f"{sid}.vision_content",
                                passed,
                                "medium" if not passed else "none",
                                evidence.get("reason") if not passed else None,
                                evidence,
                                category="visual_quality_issue",
                                automatic=False,
                            )
                        )
                    except (OSError, RuntimeError, ValueError) as exc:
                        result.checks.append(
                            Check(
                                f"{sid}.vision_evaluation",
                                False,
                                "low",
                                str(exc),
                                {"model": getattr(self.vision, "model", None)},
                                category="infrastructure_error",
                                automatic=False,
                            )
                        )
        except (OSError, RuntimeError, ValueError) as exc:
            result.checks.append(
                Check(
                    "vision.availability",
                    False,
                    "low",
                    str(exc),
                    category="infrastructure_error",
                    automatic=False,
                )
            )
        result.score, result.status = score_checks(result.checks, self.policy.pass_threshold)
        result.failures = [self._failure(check) for check in result.checks if not check.passed]
        result.input_hash = hashlib.sha256(
            f"{result.input_hash}\0vision\0{getattr(self.vision, 'model', '')}".encode()
        ).hexdigest()
        self.store.finish_evaluation(
            result.evaluation_id, self.project_id, result.status, result.score, result.to_dict()
        )
        return result

    def _scene_records(self, raw: dict, scene_id: str | None) -> list[dict]:
        if not raw:
            return []
        if "sceneId" in raw:
            records = [{"id": raw["sceneId"], "render": raw}]
        else:
            records = raw.get("scenes", [])
        selected = [item for item in records if not scene_id or item.get("id") == scene_id]
        for item in selected:
            if item.get("render") is None:
                scene_path = self.project_dir / "scenes" / str(item.get("id", "")) / "scene.json"
                try:
                    item["render"] = json.loads(scene_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    pass
        return selected

    def _failure(self, check: Check) -> Failure:
        evidence_text = json.dumps(check.evidence, sort_keys=True, default=str)
        identity = f"{check.name}\0{check.category}\0{check.reason}\0{evidence_text}"
        failure_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
        scene_id = check.evidence.get("scene_id")
        if check.name.startswith("scene_"):
            scene_id = check.name.split(".", 1)[0]
        asset_id = check.evidence.get("asset_id")
        if check.name.startswith("asset."):
            asset_id = check.name.split(".")[1]
            scene_id = check.evidence.get("scene_id")
        return Failure(
            failure_id,
            check.category or "visual_quality_issue",
            check.severity,
            check.reason or check.name,
            check.evidence,
            scene_id,
            asset_id,
            check.repair_action,
            check.automatic,
        )

    @staticmethod
    def _from_dict(data: dict, cached: bool) -> EvaluationResult:
        from aevora.evaluator.models import Check, Failure

        return EvaluationResult(
            data["evaluation_id"],
            data["project_id"],
            data["input_hash"],
            data["status"],
            data["score"],
            [Check(**item) for item in data["checks"]],
            [Failure(**item) for item in data["failures"]],
            data.get("created_at"),
            cached,
        )

    async def repair(
        self, scene_id: str | None = None, resume: bool = False
    ) -> tuple[EvaluationResult, list[dict]]:
        if resume:
            self.store.recover_interrupted(self.project_id)
        composition = self.store.composition(self.project_id)
        video_exists = bool(composition and Path(composition["output_path"]).is_file())
        result = self.evaluate(
            scene_id, include_assets=True, include_video=video_exists, force=resume
        )
        plans = RepairPlanner().plan(result)
        repair_log = []
        attempt_total = 0
        pending = (
            {item["failure_id"]: item for item in self.store.pending_repairs(self.project_id)}
            if resume
            else {}
        )
        for action in plans:
            if not action.permitted:
                repair_log.append({**action.to_dict(), "status": "blocked"})
                continue
            pending_item = pending.get(action.failure_id)
            count = self.store.repair_attempt_count(
                self.project_id, action.failure_id, scene_id=action.scene_id
            )
            if (
                not pending_item and count >= self.policy.per_scene_attempts
            ) or attempt_total >= self.policy.max_repair_attempts:
                repair_log.append({**action.to_dict(), "status": "limit_reached"})
                continue
            attempt_total += 1
            if pending_item:
                repair_id = pending_item["repair_id"]
                self.store.resume_repair(repair_id, self.project_id)
            else:
                repair_id = uuid4().hex
                before_hash = self._input_hash(scene_id, True, video_exists)
                self.store.begin_repair(
                    repair_id,
                    self.project_id,
                    result.evaluation_id,
                    action.failure_id,
                    action.action,
                    action.scene_id,
                    action.asset_id,
                    count + 1,
                    before_hash,
                    action.reason,
                )
            try:
                if action.action == "rerender_scene":
                    await self.project.render(scene_id=action.scene_id, force=True)
                elif action.action == "recompose":
                    self.project.compose(resume=False)
                elif action.action == "regenerate_narration":
                    self.project.generate_narration(scene_id=action.scene_id)
                after_hash = self._input_hash(scene_id, True, video_exists)
                self.store.finish_repair(repair_id, self.project_id, "completed", after_hash)
                repair_log.append(
                    {**action.to_dict(), "status": "completed", "repair_id": repair_id}
                )
                result = self.evaluate(
                    scene_id, include_assets=True, include_video=video_exists, force=True
                )
            except Exception as exc:  # noqa: BLE001 - persist all repair failures before returning
                self.store.finish_repair(
                    repair_id, self.project_id, "failed", error=f"{type(exc).__name__}: {exc}"
                )
                repair_log.append(
                    {
                        **action.to_dict(),
                        "status": "failed",
                        "error": str(exc),
                        "repair_id": repair_id,
                    }
                )
        return result, repair_log


def validate_assets_for_records(manager: AssetManager, records: list[dict]) -> list[Check]:
    return validate_assets(manager, records)
