from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

from videoforge.core.persistence import ProjectStore, dumps
from videoforge.core.registry import AgentRegistry


class Orchestrator:
    """Sequential agent runner with durable, input-sensitive checkpoints."""

    def __init__(
        self,
        registry: AgentRegistry,
        on_stage: Callable[[str], None] | None = None,
        store: ProjectStore | None = None,
    ):
        self.registry = registry
        self.on_stage = on_stage or (lambda _stage: None)
        self.store = store

    @staticmethod
    def _fingerprint(stage: str, state: dict[str, Any]) -> str:
        payload = f"{stage}\0{dumps(state)}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    async def execute(
        self,
        state: dict[str, Any],
        stages: list[str],
        project_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        current = dict(state)
        for stage in stages:
            agent = self.registry.get(stage)
            input_hash = self._fingerprint(stage, current)
            if self.store and project_id:
                cached = self.store.checkpoint(project_id, stage, input_hash)
                if cached is not None:
                    current = cached
                    self.store.record_stage_cached(project_id, run_id or "", stage, input_hash)
                    self.on_stage(f"{stage}:cached")
                    continue
                if not run_id:
                    raise ValueError("run_id is required when persistence is enabled")
                self.store.begin_stage(project_id, run_id, stage, input_hash)
            self.on_stage(stage)
            try:
                updates = await agent.run(dict(current))
                if not isinstance(updates, dict):
                    raise TypeError(f"Agent {stage} must return a dictionary")
                current.update(updates)
                if self.store and project_id and run_id:
                    self.store.complete_stage(project_id, run_id, stage, input_hash, current)
            except Exception as exc:
                if self.store and project_id and run_id:
                    self.store.fail_stage(project_id, run_id, stage, f"{type(exc).__name__}: {exc}")
                raise
        return current
