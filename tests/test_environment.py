"""The environment through Hermes's own execute() and file tools, on a stand-in Capsulate API (no key, no network)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import DictState

from capsulate_plugin import environment as env_mod
from capsulate_plugin import provider as provider_mod
from capsulate_plugin.environment import CapsulateEnvironment
from capsulate_plugin.provider import CapsulateProvider


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    ws = tmp_path / "workspace"
    monkeypatch.setattr(provider_mod, "WORKSPACE", str(ws))
    return str(ws)


def make_provider(config: dict[str, Any] | None = None, state: Any = None) -> CapsulateProvider:
    cfg = config or {}
    return CapsulateProvider(get_config=lambda k, d=None: cfg.get(k, d), get_state=lambda: state)


@pytest.fixture
def env(api: Any, workspace: str) -> Iterator[CapsulateEnvironment]:
    e = make_provider().create_environment(cwd=workspace, timeout=60, task_id="t1")
    yield e
    e.cleanup()


def test_a_new_environment_launches_one_capsule_and_makes_the_workspace(api: Any, env: CapsulateEnvironment, workspace: str) -> None:
    [launch] = [c["launch"] for c in api.capsules.values()]
    assert launch["templateId"] == "ubuntu-22.04-headless"
    assert "persistent" not in launch
    assert Path(workspace).is_dir()
    res = env.execute("pwd")
    assert res["returncode"] == 0
    assert res["output"].strip() == workspace


def test_output_exit_code_and_stderr_come_back_merged(env: CapsulateEnvironment) -> None:
    res = env.execute("echo out; echo err >&2; exit 3")
    assert res["returncode"] == 3
    assert "out" in res["output"] and "err" in res["output"]


def test_the_session_keeps_cwd_and_exported_variables(env: CapsulateEnvironment, workspace: str) -> None:
    assert env.execute("mkdir -p sub && cd sub && export GREETING=hello")["returncode"] == 0
    res = env.execute('pwd; echo "$GREETING"')
    assert res["output"].split() == [f"{workspace}/sub", "hello"]


def test_stdin_is_passed_inline_and_staged_when_large(env: CapsulateEnvironment) -> None:
    assert env.execute("cat", stdin_data="abc\n")["output"] == "abc\n"
    big = "x" * (300 << 10)
    res = env.execute("wc -c", stdin_data=big)
    assert res["output"].strip() == str(len(big))


def test_a_timeout_stops_the_command_with_its_output_so_far(env: CapsulateEnvironment) -> None:
    started = time.monotonic()
    res = env.execute("echo begun; sleep 30", timeout=5)
    assert res["returncode"] == 124
    assert "begun" in res["output"]
    assert "timed out" in res["output"]
    assert time.monotonic() - started < 15


def test_kill_stops_the_command_in_the_capsule(env: CapsulateEnvironment, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(env_mod, "CANCEL_POLL_SEC", 1)
    marker = tmp_path / "still-running"
    job = env._run_bash(f"sleep 37; touch {marker}", timeout=60)
    time.sleep(1.5)
    assert job.poll() is None
    job.kill()
    assert job.wait(timeout=15) == 130
    time.sleep(1)
    assert not marker.exists()
    # The stand-in runs commands on this machine, so ps also lists other test runs' processes: match exactly.
    left = [line for line in env.execute("ps -eo args")["output"].splitlines() if str(marker) in line or line.strip() == "sleep 37"]
    assert left == [], left


def test_a_template_per_task_comes_through_image(api: Any, workspace: str) -> None:
    e = make_provider({"size": "2c4g"}).create_environment(cwd=workspace, timeout=60, task_id="t2", image="my-image")
    try:
        [launch] = [c["launch"] for c in api.capsules.values()]
        assert (launch["templateId"], launch["size"]) == ("my-image", "2c4g")
    finally:
        e.cleanup()


def test_cleanup_removes_the_capsule_once(api: Any, workspace: str) -> None:
    e = make_provider().create_environment(cwd=workspace, timeout=60)
    e.cleanup()
    e.cleanup()
    assert [c["status"] for c in api.capsules.values()] == ["DESTROYED"]
    assert sum(1 for m, p in api.routes() if m == "DELETE") == 1


def test_a_capsule_past_its_time_limit_is_replaced_before_the_next_command(api: Any, env: CapsulateEnvironment) -> None:
    first = env.capsule_id
    api.expire(first)
    ended = env.execute("echo hi")
    assert ended["returncode"] == 1
    assert "has ended" in ended["output"]
    res = env.execute("echo again")
    assert res["returncode"] == 0
    assert res["output"].strip() == "again"
    assert env.capsule_id != first
    assert res.get("environment_recreated") is True
    assert len(api.capsules) == 2


def test_persistent_capsules_are_kept_and_woken_for_the_same_task(api: Any, workspace: str) -> None:
    state = DictState()
    provider = make_provider({"persistent": True, "idle_minutes": 30}, state)
    e1 = provider.create_environment(cwd=workspace, timeout=60, task_id="task/1")
    capsule_id = e1.capsule_id
    [launch] = [c["launch"] for c in api.capsules.values()]
    assert (launch["persistent"], launch["idleMinutes"]) == (True, 30)
    e1.execute("echo kept > note.txt")
    e1.cleanup()
    assert api.capsules[capsule_id]["status"] == "ACTIVE"
    assert list(state.data.values()) == [capsule_id]

    api.capsules[capsule_id]["status"] = "SUSPENDED"
    e2 = provider.create_environment(cwd=workspace, timeout=60, task_id="task/1")
    assert e2.capsule_id == capsule_id
    assert e2.execute("cat note.txt")["output"].strip() == "kept"
    assert len(api.capsules) == 1
    e2.cleanup()

    api.capsules[capsule_id]["status"] = "DESTROYED"
    e3 = provider.create_environment(cwd=workspace, timeout=60, task_id="task/1")
    assert e3.capsule_id != capsule_id
    assert list(state.data.values()) == [e3.capsule_id]
    e3.cleanup()


def test_a_nonpersistent_session_ignores_the_persistent_setting(api: Any, workspace: str) -> None:
    e = make_provider({"persistent": True}, DictState()).create_environment(
        cwd=workspace, timeout=60, container_config={"container_persistent": False}
    )
    [launch] = [c["launch"] for c in api.capsules.values()]
    assert "persistent" not in launch
    e.cleanup()
    assert [c["status"] for c in api.capsules.values()] == ["DESTROYED"]


def test_a_plan_without_persistent_computers_gets_a_clear_error(api: Any, workspace: str) -> None:
    api.fail_next("POST", "/sessions", 403, {"error": "forbidden", "message": "persistent computers are not in your plan"})
    with pytest.raises(RuntimeError, match="does not include persistent computers"):
        make_provider({"persistent": True}, DictState()).create_environment(cwd=workspace, timeout=60)


def test_fetch_file_copies_a_file_out_whole(env: CapsulateEnvironment, workspace: str, tmp_path: Path) -> None:
    from tools.environments.base import FileFetchError

    data = bytes(range(256)) * 8192  # 2 MiB: its base64 comes back through the files API
    Path(workspace, "blob.bin").write_bytes(data)
    dest = tmp_path / "out.bin"
    env.fetch_file(f"{workspace}/blob.bin", dest, max_bytes=4 << 20)
    assert dest.read_bytes() == data
    with pytest.raises(FileFetchError, match="delivery limit"):
        env.fetch_file(f"{workspace}/blob.bin", dest, max_bytes=1000)
    with pytest.raises(FileFetchError, match="could not read"):
        env.fetch_file(f"{workspace}/missing.bin", dest, max_bytes=1000)


def test_hermes_file_tools_read_and_write_through_the_capsule(env: CapsulateEnvironment, workspace: str) -> None:
    from tools.builtin.files.operations import ShellFileOperations

    ops = ShellFileOperations(env, cwd=workspace)
    assert ops.write_file(f"{workspace}/notes.txt", "one\ntwo\n").error is None
    assert Path(workspace, "notes.txt").read_text() == "one\ntwo\n"
    read = ops.read_file(f"{workspace}/notes.txt")
    assert read.error is None and "two" in read.content


def test_a_byte_exact_read_larger_than_one_exec_answer(env: CapsulateEnvironment, workspace: str) -> None:
    from tools.builtin.files.operations import ShellFileOperations

    data = bytes((i * 7) % 251 for i in range(3 << 20))
    Path(workspace, "big.bin").write_bytes(data)
    result = ShellFileOperations(env, cwd=workspace).read_file_bytes(f"{workspace}/big.bin")
    assert result.error is None
    import base64

    assert base64.b64decode(result.base64_content or "") == data


def test_output_larger_than_one_exec_answer_comes_back_whole(env: CapsulateEnvironment) -> None:
    res = env.execute("head -c 3000000 /dev/zero | tr '\\0' y; echo; echo end")
    assert res["returncode"] == 0
    assert res["output"].count("y") == 3_000_000
    assert res["output"].rstrip().endswith("end")


def test_an_answer_lost_after_the_command_finished_does_not_run_it_twice(api: Any, env: CapsulateEnvironment, tmp_path: Path) -> None:
    # Review of the catalog entry: a start whose answer the network dropped after the command ended was asked again
    # and ran the command a second time. The finished job's tombstone now answers that retry instead.
    counter = tmp_path / "runs"
    assert env.execute("true")["returncode"] == 0
    env.shell._sleep = lambda _s: None
    api.drop_next_answer("POST", "/exec", 502, "Exec failed: the node did not answer")
    res = env.execute(f"echo run >> {counter}")
    assert counter.read_text() == "run\n"
    assert res["returncode"] == 1
    assert "ran (exit code 0)" in res["output"] and "not run again" in res["output"]
    again = env.execute(f"echo run >> {counter}; cat {counter}")
    assert again["returncode"] == 0
    assert counter.read_text() == "run\nrun\n"


def test_a_start_that_reaches_its_job_again_only_reports_on_it(env: CapsulateEnvironment, tmp_path: Path) -> None:
    from capsulate_plugin import _shell

    counter = tmp_path / "runs"
    job = _shell._JOB_PREFIX + "testsameid0123456789"
    start = ["/bin/sh", "-c", _shell._JOB, _shell._HEADER, "start", job, "5", "1000", "0", "0", "", "0", "", "1", "0"]
    argv = [*start, "/bin/sh", "-c", f"echo run >> {counter}; echo out"]
    first = _shell._read_answer(env.shell.capsule.exec(argv, timeout_sec=30))
    assert (first.state, first.code, first.stdout) == ("done", 0, "out\n")
    second = _shell._read_answer(env.shell.capsule.exec(argv, timeout_sec=30))
    assert (second.state, second.code) == ("spent", 0)
    assert counter.read_text() == "run\n"
    Path(job + ".end").unlink()


def test_settings_come_from_the_plugin_never_the_process_environment(api: Any, workspace: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Review of the catalog entry: process-wide CAPSULATE_* variables are shared by every Hermes profile in the process.
    monkeypatch.setenv("CAPSULATE_TEAM_ID", "team-of-another-profile")
    monkeypatch.setenv("CAPSULATE_TOKEN", "token-of-another-profile")
    e = make_provider().create_environment(cwd=workspace, timeout=60)
    try:
        [launch] = [c["launch"] for c in api.capsules.values()]
        assert "teamId" not in launch
    finally:
        e.cleanup()


def test_the_client_ignores_capsulate_variables_in_the_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAPSULATE_BASE_URL", "http://elsewhere.example")
    monkeypatch.setenv("CAPSULATE_ALLOW_INSECURE_BASE_URL", "1")
    monkeypatch.setenv("CAPSULATE_TEAM_ID", "team-of-another-profile")
    monkeypatch.setenv("CAPSULATE_TOKEN", "token-of-another-profile")
    client = env_mod._client("cap_live_profile_key", None)
    assert client._cfg.base_url == "https://api.capsulate.dev/api/v1"
    assert client._cfg.team_id is None and client._cfg.token is None
    assert client._cfg.auth_headers() == {"Authorization": "Bearer cap_live_profile_key"}
    assert env_mod._client("cap_live_profile_key", "https://api.example.test")._cfg.base_url == "https://api.example.test/api/v1"
    assert env_mod._client("cap_live_profile_key", "http://127.0.0.1:8080")._cfg.base_url == "http://127.0.0.1:8080/api/v1"
    with pytest.raises(ValueError, match="plain http"):
        env_mod._client("cap_live_profile_key", "http://elsewhere.example")
