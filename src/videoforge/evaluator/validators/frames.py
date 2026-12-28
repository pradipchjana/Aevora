from __future__ import annotations

from pathlib import Path

from videoforge.evaluator.models import Check
from videoforge.evaluator.validators.png import inspect_frame


def validate_scene_frames(
    project_dir: Path,
    scene_id: str,
    expected: tuple[int, int] | None,
    policy,
    expected_count: int | None = None,
) -> list[Check]:
    directory = project_dir / "scenes" / scene_id / "frames"
    if not directory.is_dir():
        return [
            Check(
                f"{scene_id}.frames_exist",
                False,
                "critical",
                f"Frame directory is missing: {directory}",
                {"path": str(directory)},
                category="rendering_error",
                repair_action="rerender_scene",
                automatic=True,
            )
        ]
    files = sorted(directory.glob("frame_*.png"))
    if not files:
        return [
            Check(
                f"{scene_id}.frames_exist",
                False,
                "critical",
                "No rendered frames found",
                {"path": str(directory)},
                category="rendering_error",
                repair_action="rerender_scene",
                automatic=True,
            )
        ]
    checks = []
    indices = []
    for path in files:
        try:
            index = int(path.stem.removeprefix("frame_"))
            indices.append(index)
            details = inspect_frame(
                path, expected, policy.black_luminance_threshold, policy.black_pixel_fraction
            )
            checks.append(
                Check(
                    f"{scene_id}.frame_{index:06d}.integrity",
                    True,
                    evidence={"path": str(path), **details},
                )
            )
            if details["nearly_black"]:
                checks.append(
                    Check(
                        f"{scene_id}.frame_{index:06d}.black",
                        False,
                        "high",
                        "Frame is nearly black",
                        {"path": str(path), **details},
                        category="visual_quality_issue",
                        repair_action="rerender_scene",
                        automatic=True,
                    )
                )
        except (OSError, ValueError, TypeError) as exc:
            checks.append(
                Check(
                    f"{scene_id}.{path.name}.integrity",
                    False,
                    "critical",
                    str(exc),
                    {"path": str(path)},
                    category="rendering_error",
                    repair_action="rerender_scene",
                    automatic=True,
                )
            )
    expected_indices = list(range(len(files)))
    sequence_ok = sorted(indices) == expected_indices and len(set(indices)) == len(indices)
    checks.append(
        Check(
            f"{scene_id}.frame_sequence",
            sequence_ok,
            "critical" if not sequence_ok else "none",
            None
            if sequence_ok
            else "Frame indices are missing, duplicated, or do not start at zero",
            {"indices": indices},
            category="rendering_error",
            repair_action="rerender_scene",
            automatic=True,
        )
    )
    if expected_count is not None:
        count_ok = len(files) == expected_count
        checks.append(
            Check(
                f"{scene_id}.frame_count",
                count_ok,
                "critical" if not count_ok else "none",
                f"Expected {expected_count} frames, found {len(files)}" if not count_ok else None,
                {"expected": expected_count, "actual": len(files)},
                category="rendering_error",
                repair_action="rerender_scene",
                automatic=True,
            )
        )
    return checks
