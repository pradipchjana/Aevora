from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from videoforge.evaluator.models import Check
from videoforge.models import SceneManifest
from videoforge.rendering.schema import SceneDocument


def validate_manifest(
    project_dir: Path, selected_scene: str | None = None
) -> tuple[list[Check], dict]:
    path = project_dir / "scene_manifest.json"
    if not path.is_file():
        return [
            Check(
                "manifest_exists",
                False,
                "critical",
                f"Manifest missing: {path}",
                category="manifest_error",
            )
        ], {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "sceneId" in raw:
            documents = [SceneDocument.model_validate(raw)]
            if selected_scene and raw["sceneId"] != selected_scene:
                raise ValueError(f"Scene not found: {selected_scene}")
        else:
            manifest = SceneManifest.model_validate(raw)
            documents = [scene.render for scene in manifest.scenes if scene.render]
        if selected_scene:
            documents = [doc for doc in documents if doc.scene_id == selected_scene]
            if not documents:
                raise ValueError(f"Scene not found or has no render definition: {selected_scene}")
        checks = [Check("manifest_schema", True, evidence={"scenes": len(documents)})]
        for document in documents:
            missing_assets = [
                asset_path
                for asset_path in document.assets.values()
                if not (project_dir / asset_path).is_file()
            ]
            checks.append(
                Check(
                    f"{document.scene_id}.asset_references",
                    not missing_assets,
                    "critical" if missing_assets else "none",
                    f"Missing scene assets: {missing_assets}" if missing_assets else None,
                    {"missing": missing_assets},
                    category="missing_asset",
                    repair_action="regenerate_asset" if missing_assets else None,
                    automatic=False,
                )
            )
            checks.extend(
                [
                    Check(
                        f"{document.scene_id}.duration",
                        document.duration > 0,
                        "critical" if document.duration <= 0 else "none",
                        "Scene duration must be positive" if document.duration <= 0 else None,
                        {"duration": document.duration},
                        category="manifest_error",
                    ),
                    Check(
                        f"{document.scene_id}.objects",
                        bool(document.objects),
                        "medium" if not document.objects else "none",
                        "Scene contains no renderable objects" if not document.objects else None,
                        {"object_count": len(document.objects)},
                        category="visual_quality_issue",
                        repair_action="edit_manifest",
                        automatic=False,
                    ),
                    Check(
                        f"{document.scene_id}.lighting",
                        bool(document.lights),
                        "low" if not document.lights else "none",
                        "Scene has no explicit lights; renderer defaults may be dark"
                        if not document.lights
                        else None,
                        {"light_count": len(document.lights)},
                        category="visual_quality_issue",
                    ),
                    Check(
                        f"{document.scene_id}.camera",
                        document.camera.far > document.camera.near,
                        "critical" if document.camera.far <= document.camera.near else "none",
                        category="manifest_error",
                    ),
                ]
            )
        return checks, raw
    except (OSError, json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
        return [
            Check(
                "manifest_schema",
                False,
                "critical",
                str(exc),
                category="manifest_error",
                repair_action="edit_manifest",
                automatic=False,
            )
        ], {}
