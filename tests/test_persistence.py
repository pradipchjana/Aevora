import sqlite3
import sys
from types import ModuleType

import pytest

from aevora.core.agent import Agent
from aevora.core.orchestrator import Orchestrator
from aevora.core.persistence import ProjectStore, _lock_file, _unlock_file
from aevora.core.registry import AgentRegistry


def test_connection_context_closes_database_connection(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")

    with store._connection() as connection:
        connection.execute("SELECT 1")

    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute("SELECT 1")


def test_schema_initialization_preserves_existing_project_data(tmp_path):
    database = tmp_path / "runtime.sqlite3"
    store = ProjectStore(database)
    store.create_project("p1", tmp_path, "demo")

    reloaded_store = ProjectStore(database)

    assert reloaded_store.project("p1")["prompt"] == "demo"


class CountingAgent(Agent):
    def __init__(self, name, key, value):
        self.name, self.key, self.value = name, key, value
        self.calls = 0

    async def run(self, state):
        self.calls += 1
        return {self.key: self.value}


@pytest.mark.asyncio
async def test_completed_stage_is_reused_after_resume(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")
    store.create_project("p1", tmp_path, "demo")
    first = CountingAgent("first", "a", 1)
    second = CountingAgent("second", "b", 2)
    registry = AgentRegistry()
    registry.register(first)
    registry.register(second)

    run_id = store.start_run("p1")
    result = await Orchestrator(registry, store=store).execute(
        {"seed": True}, ["first", "second"], project_id="p1", run_id=run_id
    )
    store.finish_run("p1", run_id, "completed")
    assert result == {"seed": True, "a": 1, "b": 2}

    run_id = store.start_run("p1")
    resumed = await Orchestrator(registry, store=store).execute(
        {"seed": True}, ["first", "second"], project_id="p1", run_id=run_id
    )
    store.finish_run("p1", run_id, "completed")

    assert resumed == result
    assert first.calls == second.calls == 1
    assert [s["status"] for s in store.status("p1")["stages"]] == ["completed", "completed"]


@pytest.mark.asyncio
async def test_changed_upstream_state_invalidates_downstream_checkpoint(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")
    store.create_project("p1", tmp_path, "demo")
    agent = CountingAgent("first", "answer", 1)
    registry = AgentRegistry()
    registry.register(agent)
    runner = Orchestrator(registry, store=store)

    run_id = store.start_run("p1")
    await runner.execute({"prompt": "one"}, ["first"], project_id="p1", run_id=run_id)
    store.finish_run("p1", run_id, "completed")

    run_id = store.start_run("p1")
    await runner.execute({"prompt": "two"}, ["first"], project_id="p1", run_id=run_id)
    store.finish_run("p1", run_id, "completed")
    assert agent.calls == 2


@pytest.mark.asyncio
async def test_failed_stage_is_logged_and_can_be_retried(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")
    store.create_project("p1", tmp_path, "demo")

    class Flaky(Agent):
        name = "flaky"
        calls = 0

        async def run(self, state):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary provider failure")
            return {"ok": True}

    agent = Flaky()
    registry = AgentRegistry()
    registry.register(agent)
    runner = Orchestrator(registry, store=store)

    run_id = store.start_run("p1")
    with pytest.raises(RuntimeError):
        await runner.execute({}, ["flaky"], project_id="p1", run_id=run_id)
    store.finish_run("p1", run_id, "failed")

    run_id = store.start_run("p1")
    result = await runner.execute({}, ["flaky"], project_id="p1", run_id=run_id)
    store.finish_run("p1", run_id, "completed")

    assert result["ok"] is True
    assert agent.calls == 2
    assert any(event["event_type"] == "stage.failed" for event in store.events("p1"))


def test_interrupted_running_stage_is_recovered(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")
    store.create_project("p1", tmp_path, "demo")
    run_id = store.start_run("p1")
    store.begin_stage("p1", run_id, "stuck", "hash")

    assert store.recover_interrupted("p1") == 1
    stage = store.status("p1")["stages"][0]
    assert stage["status"] == "pending"
    assert store.events("p1")[-1]["event_type"] == "stage.recovered"


def test_checkpoint_round_trips_pydantic_agent_outputs(tmp_path):
    from aevora.models import ScriptDocument, ScriptSection

    store = ProjectStore(tmp_path / "runtime.sqlite3")
    store.create_project("p1", tmp_path, "demo")
    run_id = store.start_run("p1")
    state = {
        "script": ScriptDocument(
            title="Demo",
            target_duration_seconds=8,
            sections=[ScriptSection(heading="Start", narration="Hello", estimated_seconds=8)],
        )
    }
    store.begin_stage("p1", run_id, "scriptwriter", "fingerprint")
    store.complete_stage("p1", run_id, "scriptwriter", "fingerprint", state)

    restored = store.checkpoint("p1", "scriptwriter", "fingerprint")
    assert isinstance(restored["script"], ScriptDocument)
    assert restored["script"].sections[0].narration == "Hello"


def test_project_lock_rejects_concurrent_run(tmp_path):
    store = ProjectStore(tmp_path / "runtime.sqlite3")
    store.create_project("p1", tmp_path, "demo")

    with (
        store.project_lock("p1"),
        pytest.raises(RuntimeError, match="already running"),
        store.project_lock("p1"),
    ):
        pass


def test_windows_project_lock_uses_one_byte_msvcrt_region(tmp_path, monkeypatch):
    module = ModuleType("msvcrt")
    module.LK_NBLCK = 1
    module.LK_UNLCK = 2
    calls = []
    module.locking = lambda descriptor, operation, length: calls.append(
        (descriptor, operation, length)
    )
    monkeypatch.setitem(sys.modules, "msvcrt", module)
    lock_path = tmp_path / "windows.lock"

    with lock_path.open("a+") as handle:
        _lock_file(handle, windows=True)
        handle.seek(0)
        assert handle.read() == "\0"
        _unlock_file(handle, windows=True)

    assert [operation for _, operation, _ in calls] == [module.LK_NBLCK, module.LK_UNLCK]
    assert all(length == 1 for _, _, length in calls)
