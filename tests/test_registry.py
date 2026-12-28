import pytest
from videoforge.core.registry import AgentRegistry


class Dummy:
    name = "dummy"


def test_registry_rejects_duplicate_names():
    registry = AgentRegistry()
    registry.register(Dummy())
    with pytest.raises(ValueError):
        registry.register(Dummy())
