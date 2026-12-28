from __future__ import annotations

from videoforge.evaluator.models import EvaluationResult, RepairAction


class RepairPlanner:
    def plan(self, result: EvaluationResult) -> list[RepairAction]:
        actions = []
        seen: set[tuple[str, str | None, str | None]] = set()
        for failure in result.failures:
            action = failure.suggested_action or "manual_review"
            target = (action, failure.scene_id, failure.asset_id)
            if target in seen:
                continue
            seen.add(target)
            permitted = failure.automatic and action in {
                "rerender_scene",
                "recompose",
                "regenerate_narration",
            }
            reason = (
                "Deterministic failure has a scoped repair action"
                if permitted
                else "No safe automatic repair is available for this failure"
            )
            if action == "rerender_scene" and not failure.scene_id:
                permitted, reason = False, "Scene ID is required to rerender a scene"
            actions.append(
                RepairAction(
                    failure.failure_id,
                    action,
                    failure.scene_id,
                    failure.asset_id,
                    permitted,
                    reason,
                )
            )
        return actions
