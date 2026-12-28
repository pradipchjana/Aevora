from __future__ import annotations

from pathlib import Path

from videoforge.assets.manager import AssetManager, validate_media
from videoforge.evaluator.models import Check


def validate_assets(manager: AssetManager, records: list[dict] | None = None) -> list[Check]:
    checks = []
    for record in records if records is not None else manager.store.assets(manager.project_id):
        valid = manager.validate_record(record)
        reason = None if valid else "File is missing, size changed, or SHA-256 does not match"
        if valid:
            try:
                validate_media(Path(record["file_path"]), record["asset_type"], record["mime_type"])
            except (OSError, ValueError) as exc:
                valid, reason = False, str(exc)
        checks.append(
            Check(
                f"asset.{record['asset_id']}.integrity",
                valid,
                "none" if valid else "critical",
                reason,
                {
                    "path": record["file_path"],
                    "sha256": record["sha256"],
                    "asset_type": record["asset_type"],
                    "scene_id": record.get("scene_id"),
                },
                category="corrupt_asset" if not valid else None,
                repair_action=(
                    "regenerate_narration"
                    if not valid and record["asset_type"] == "narration"
                    else "regenerate_asset"
                    if not valid
                    else None
                ),
                automatic=record["asset_type"] == "narration",
            )
        )
    return checks
