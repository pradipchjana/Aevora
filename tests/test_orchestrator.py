import pytest
from videoforge.core.registry import AgentRegistry
from videoforge.core.orchestrator import Orchestrator


class AddAgent:
    def __init__(self, name, key, value):
        self.name, self.key, self.value = name, key, value

    async def run(self, state):
        return {self.key: self.value}


@pytest.mark.asyncio
async def test_orchestrator_runs_stages_in_order():
    registry = AgentRegistry()
    registry.register(AddAgent("one", "a", 1))
    registry.register(AddAgent("two", "b", 2))
    result = await Orchestrator(registry).execute({}, ["one", "two"])
    assert result == {"a": 1, "b": 2}
