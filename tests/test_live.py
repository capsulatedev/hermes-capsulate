"""The backend against Capsulate itself, through Hermes's own execute() and file tools.

Runs only with CAPSULATE_LIVE=1 and CAPSULATE_API_KEY; launches one capsule and removes it:

    CAPSULATE_LIVE=1 CAPSULATE_API_KEY=... pytest tests/test_live.py -v -s
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from typing import Any

import pytest

from capsulate_plugin.provider import CapsulateProvider

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("CAPSULATE_LIVE") != "1" or not os.environ.get("CAPSULATE_API_KEY"),
        reason="live test: set CAPSULATE_LIVE=1 and CAPSULATE_API_KEY (it launches a capsule and spends a few credits)",
    ),
]


@pytest.fixture
def env() -> Iterator[Any]:
    # The key stays in the environment (the autouse fixture leaves it there for live tests): never pass it as a
    # fixture value or argument, which pytest prints in a failure's traceback.
    config = {"template": os.environ.get("CAPSULATE_LIVE_TEMPLATE") or "ubuntu-22.04-headless"}
    if os.environ.get("CAPSULATE_BASE_URL"):
        config["base_url"] = os.environ["CAPSULATE_BASE_URL"]
    provider = CapsulateProvider(get_config=lambda k, d=None: config.get(k, d))
    e = provider.create_environment(cwd="/workspace", timeout=180, task_id="live")
    print(f"\nlaunched capsule {e.capsule_id}")
    try:
        yield e
    finally:
        e.cleanup()
        print(f"removed capsule {e.capsule_id}")


def test_live_session(env: Any) -> None:
    from tools.builtin.files.operations import ShellFileOperations

    res = env.execute("pwd; id -un; uname -s")
    assert res["returncode"] == 0, res
    assert res["output"].split()[:3] == ["/workspace", "root", "Linux"]

    assert env.execute("mkdir -p proj && cd proj && export MARK=kept")["returncode"] == 0
    assert env.execute('pwd; echo "$MARK"')["output"].split() == ["/workspace/proj", "kept"]

    assert env.execute("cat", stdin_data="from stdin\n")["output"] == "from stdin\n"

    started = time.monotonic()
    timed = env.execute("echo begun; sleep 120", timeout=10)
    assert timed["returncode"] == 124 and "begun" in timed["output"], timed
    assert time.monotonic() - started < 40

    long = env.execute("sleep 75; echo finished", timeout=150)
    assert long["returncode"] == 0 and long["output"].strip().endswith("finished"), long

    big = env.execute("head -c 3000000 /dev/zero | tr '\\0' y; echo")
    assert big["output"].count("y") == 3_000_000

    ops = ShellFileOperations(env, cwd="/workspace")
    assert ops.write_file("/workspace/notes.txt", "one\ntwo\n").error is None
    read = ops.read_file("/workspace/notes.txt")
    assert read.error is None and "two" in read.content
