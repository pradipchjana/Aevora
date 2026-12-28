from collections.abc import Callable
from typing import Any
from videoforge.core.registry import AgentRegistry


class Orchestrator:
    """Small deterministic runtime. Workflow policy lives here, not in agents."""

    def __init__(self, registry: AgentRegistry, on_stage: Callable[[str], None] | None = None):
        self.registry = registry
        self.on_stage = on_stage or (lambda _stage: None)

    async def execute(self, state: dict[str, Any], stages: list[str]) -> dict[str, Any]:
        current = dict(state)
        for stage in stages:
            self.on_stage(stage)
            updates = await self.registry.get(stage).run(dict(current))
            if not isinstance(updates, dict):
                raise TypeError(f"Agent {stage} must return a dictionary")
            current.update(updates)
        return current
