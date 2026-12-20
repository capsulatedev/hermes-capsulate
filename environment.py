"""The Capsulate terminal environment: Hermes's shell, snapshots and file tools, run in a Capsulate capsule.

Hermes's ``BaseEnvironment`` keeps the session (shell snapshot, working directory, timeouts, interrupts) and hands
each command to ``_run_bash`` as one bash script. Here that script runs as a job in the capsule through the shared
runner in ``_shell.py``: one HTTPS call starts it and waits up to a minute in the capsule, longer commands are waited
for in further calls, and its merged output comes back on a local pipe that Hermes drains as it would a process.
Output past 1 MiB, large stdin and large scripts travel through the capsule's files API.

A capsule that ends under a session (a Free capsule ends at minute 60) is replaced before the next command, and
Hermes is told the environment was recreated.
"""

from __future__ import annotations

import hashlib
import logging
import os
import select
import subprocess
import threading
import time
import weakref
from typing import Any

from capsulate import Capsulate, CapsulateError, Capsule
from tools.environments import BaseEnvironment

from ._shell import Shell, capsule_ended

logger = logging.getLogger(__name__)

#: The most output one command returns (its last bytes). Past 1 MiB it comes through the files API. Hermes trims a
#: terminal command's output on its side; this bound is for its full-fidelity reads, such as the file tool reading a
#: document of up to 50 MiB as base64.
MAX_OUTPUT_BYTES = 80 << 20
#: How often a running command checks whether Hermes stopped it (one exec call at most this long).
CANCEL_POLL_SEC = 15
#: Seconds to wait for a new or woken capsule to be ready.
READY_TIMEOUT_SEC = 180
#: The API address when the plugin's ``base_url`` setting is empty.
DEFAULT_BASE_URL = "https://api.capsulate.dev"

_GONE_STATUSES = frozenset({"DESTROYING", "DESTROYED", "ERROR", "FAILED", "TERMINATED", "EXPIRED"})


def _inner_timeout(timeout: int) -> int:
    """The timeout enforced in the capsule: a little under Hermes's own, so the output so far comes back first."""
    if timeout <= 0:
        return 0
    return max(1, timeout - min(3, max(1, timeout // 10)))


def _client(api_key: str, base_url: str | None) -> Capsulate:
    """A client configured by this plugin's settings alone.

    The SDK fills what it is not given from the process environment (``CAPSULATE_BASE_URL``, ``CAPSULATE_TEAM_ID``,
    ``CAPSULATE_ALLOW_INSECURE_BASE_URL``, ``CAPSULATE_TOKEN``), which every Hermes profile in the process shares. So
    the address is always given (the ``base_url`` setting, else the default), plain http is refused except to a
    loopback address, and the team and token the SDK may have read are cleared: an API key launches into its own
    team, and the key from this profile's secret scope is the only credential."""
    client = Capsulate(api_key, base_url=base_url or DEFAULT_BASE_URL, allow_insecure_base_url=False)
    cfg = client._cfg  # the SDK has no public switch for this yet; tests/test_environment.py pins the behaviour
    cfg.team_id = None
    cfg.token = None
    return client


def _describe(e: BaseException) -> str:
    if isinstance(e, CapsulateError):
        if e.status == 0:
            return f"could not reach the Capsulate API ({e})"
        if e.status in (401, 403):
            return f"the Capsulate API refused the key ({e.status}): check CAPSULATE_API_KEY and its scopes"
        if e.status == 402:
            return "the Capsulate team is out of credits (402): add credits in the dashboard"
    return str(e)


class Launcher:
    """Opens the capsule a Hermes task runs in: a new one, or with ``persistent`` the task's own, woken."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str | None,
        template: str,
        size: str | None,
        region: str | None,
        persistent: bool,
        idle_minutes: int,
        state: Any,
        task_id: str,
        client: Capsulate | None = None,
    ) -> None:
        self.template, self.size, self.region = template, size, region
        self.persistent, self.idle_minutes = persistent, idle_minutes
        self.state, self.task_id = state, task_id
        self.client = client or _client(api_key, base_url)

    def _key(self) -> str:
        # Plugin state keys allow few characters; a task id may hold any.
        return "capsule:" + hashlib.sha256(self.task_id.encode("utf-8")).hexdigest()[:40]

    def recorded(self) -> str | None:
        if not self.persistent or self.state is None:
            return None
        value = self.state.get(self._key())
        return value if isinstance(value, str) and value else None

    def forget(self) -> None:
        if self.persistent and self.state is not None:
            self.state.set(self._key(), None)

    def open(self) -> Capsule:
        recorded = self.recorded()
        if recorded:
            woken = self._wake(recorded)
            if woken is not None:
                return woken
            self.forget()
        opts: dict[str, Any] = {"size": self.size, "region": self.region}
        if self.persistent:
            opts.update(persistent=True, idle_minutes=self.idle_minutes)
        try:
            capsule = self.client.capsules.launch(self.template, wait_timeout=READY_TIMEOUT_SEC, **opts)
        except CapsulateError as e:
            if self.persistent and e.status == 403:
                raise RuntimeError(
                    "Capsulate refused a persistent capsule: the team's plan does not include persistent computers, "
                    "or all of them are in use. Set plugins.entries.capsulate.settings.persistent to false, or remove "
                    f"one in the dashboard. ({e})"
                ) from e
            raise RuntimeError(f"Capsulate could not start a capsule from {self.template!r}: {_describe(e)}") from e
        if self.persistent and self.state is not None:
            self.state.set(self._key(), capsule.id)
        logger.info("capsulate: started capsule %s from %s", capsule.id, self.template)
        return capsule

    def _wake(self, capsule_id: str) -> Capsule | None:
        try:
            capsule = self.client.capsules.get(capsule_id)
            if capsule.status in _GONE_STATUSES:
                return None
            if capsule.status == "SUSPENDED":
                capsule.resume()
                capsule.refresh()
            capsule.wait_until_active(timeout=READY_TIMEOUT_SEC)
        except CapsulateError as e:
            if capsule_ended(e):
                return None
            raise RuntimeError(f"Capsulate could not wake capsule {capsule_id}: {_describe(e)}") from e
        logger.info("capsulate: reusing capsule %s for this task", capsule_id)
        return capsule

    def destroy(self, capsule_id: str) -> None:
        """Remove the capsule; one that is already gone counts as removed. Raises while it may still be running."""
        try:
            self.client.capsules.destroy(capsule_id)
        except CapsulateError as e:
            if capsule_ended(e):
                return
            raise

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:  # pragma: no cover  # closing a client never matters to the caller
            pass


class _Job:
    """A command running in the capsule, shaped as Hermes's ``ProcessHandle``: merged text output on a local pipe,
    then the exit code. ``kill()`` stops the command in the capsule within ``CANCEL_POLL_SEC``."""

    def __init__(self, env: CapsulateEnvironment, script: str, *, login: bool, timeout: int, stdin: str | None) -> None:
        read_fd, self._write_fd = os.pipe()
        self.stdout = os.fdopen(read_fd, "r", encoding="utf-8", errors="replace")
        self._cancel = threading.Event()
        self._finished = threading.Event()
        self._returncode: int | None = None
        self._thread = threading.Thread(target=self._run, args=(env, script, login, timeout, stdin), name="capsulate-job", daemon=True)
        self._thread.start()

    @property
    def returncode(self) -> int | None:
        return self._returncode

    @property
    def pid(self) -> int:
        return -1

    def poll(self) -> int | None:
        return self._returncode

    def kill(self) -> None:
        self._cancel.set()

    terminate = kill

    def wait(self, timeout: float | None = None) -> int:
        if not self._finished.wait(timeout):
            raise subprocess.TimeoutExpired("capsulate", timeout or 0)
        assert self._returncode is not None
        return self._returncode

    def _run(self, env: CapsulateEnvironment, script: str, login: bool, timeout: int, stdin: str | None) -> None:
        text, code = "", 1
        try:
            res = env.shell.run(
                script=script,
                login=login,
                timeout=_inner_timeout(timeout),
                stdin=stdin,
                merge_stderr=True,
                max_output=env.max_output,
                cancel=self._cancel,
                cancel_poll_sec=CANCEL_POLL_SEC,
            )
            text = res.stdout
            if res.truncated:
                text = f"[output cut to its last {env.max_output} bytes]\n{text}"
            sep = "" if not text or text.endswith("\n") else "\n"
            if res.timed_out:
                text, code = f"{text}{sep}[Command timed out after {timeout}s]", 124
            elif res.cancelled:
                code = 130
            elif res.exit_code is None:
                text, code = f"{text}{sep}[the command was killed]", 137
            else:
                code = res.exit_code
        except Exception as e:
            if env.note_failure(e):
                text = (
                    f"[capsulate: capsule {env.capsule_id} has ended (removed, or past its plan's time limit: "
                    "60 minutes on Free). The next command starts in a new capsule; files written here are gone.]\n"
                )
            else:
                text = f"[capsulate: {_describe(e)}]\n"
                logger.warning("capsulate: command failed in capsule %s: %s", env.capsule_id, e)
        finally:
            self._emit(text.encode("utf-8", "surrogateescape"))
            try:
                os.close(self._write_fd)
            except OSError:
                pass
            self._returncode = code
            self._finished.set()

    def _emit(self, data: bytes) -> None:
        """Write the output for Hermes's drain; give up if nobody reads it for 30 seconds (Hermes moved on)."""
        view = memoryview(data)
        if os.name == "nt":  # pragma: no cover  # select() cannot wait on a pipe there
            while view:
                try:
                    view = view[os.write(self._write_fd, view[: 1 << 16]) :]
                except OSError:
                    return
            return
        os.set_blocking(self._write_fd, False)
        idle_until = time.monotonic() + 30
        while view:
            try:
                view = view[os.write(self._write_fd, view[: 1 << 16]) :]
                idle_until = time.monotonic() + 30
            except BlockingIOError:
                if time.monotonic() > idle_until:
                    return
                select.select([], [self._write_fd], [], 0.5)
            except OSError:  # the reader closed its end
                return


class CapsulateEnvironment(BaseEnvironment):
    """One Hermes terminal session in a Capsulate capsule."""

    # Hermes passes stdin as data; the runner sends it with the command, or through the files API when it is large.
    _stdin_mode = "payload"
    # The first command in a capsule just started from a warm pool may take a few seconds longer.
    _snapshot_timeout = 90

    def __init__(
        self, *, launcher: Launcher, cwd: str, timeout: int, workspace: str = "/workspace", max_output: int = MAX_OUTPUT_BYTES
    ) -> None:
        super().__init__(cwd=cwd if cwd and cwd != "~" else workspace, timeout=timeout)
        self._launcher = launcher
        self._workspace = workspace
        self.max_output = max_output
        self._lock = threading.RLock()
        self._gone = False
        self._closed = False
        self._jobs: weakref.WeakSet[_Job] = weakref.WeakSet()
        self._capsule = launcher.open()
        self.shell = Shell(self._capsule)
        try:
            self._prepare()
        except Exception:
            if not launcher.persistent:
                try:
                    launcher.destroy(self._capsule.id)
                except Exception:  # pragma: no cover  # the first error is the one to report
                    logger.warning("capsulate: could not remove capsule %s after a failed start", self._capsule.id)
            raise
        self.init_session()

    @property
    def capsule_id(self) -> str:
        return self._capsule.id

    @property
    def capsule(self) -> Capsule:
        return self._capsule

    def _prepare(self) -> None:
        """Make the working directories (as the capsule's exec user, owned by it)."""
        for directory in dict.fromkeys(d for d in (self._workspace, self.cwd) if d.startswith("/")):
            res = self.shell.run(["true"], cwd=directory, make_cwd=True, timeout=60)
            if res.exit_code != 0:
                raise RuntimeError(f"capsule {self._capsule.id} could not create {directory}: {res.stderr.strip()[:300]}")

    def note_failure(self, e: BaseException) -> bool:
        """Record that the capsule has ended, so the next command starts a new one. True when it has."""
        if capsule_ended(e):
            self._gone = True
            return True
        return False

    # --- BaseEnvironment ---------------------------------------------------------

    def _run_bash(self, cmd_string: str, *, login: bool = False, timeout: int = 120, stdin_data: str | None = None) -> _Job:
        if self._closed:
            raise RuntimeError(f"Capsulate: the session's capsule {self._capsule.id} was already released")
        job = _Job(self, cmd_string, login=login, timeout=timeout, stdin=stdin_data)
        self._jobs.add(job)
        return job

    def _before_execute(self) -> None:
        super()._before_execute()
        if self._gone:
            self._recreate()

    def _recreate(self) -> None:
        with self._lock:
            if not self._gone or self._closed:
                return
            old = self._capsule.id
            self._launcher.forget()
            try:
                capsule = self._launcher.open()
            except Exception as e:
                raise RuntimeError(f"Capsulate: capsule {old} has ended and a new one could not start: {e}") from e
            self._capsule, self.shell, self._gone = capsule, Shell(capsule), False
            self._prepare()
            self._snapshot_ready = False
            self.init_session()
        mark = getattr(self, "_mark_recreated", None)
        if callable(mark):
            mark()
        logger.warning("capsulate: capsule %s ended; continuing in new capsule %s", old, capsule.id)

    def cleanup(self) -> None:
        """Release the capsule: removed, or with ``persistent`` left to sleep with its files. Safe to repeat."""
        with self._lock:
            if self._closed:
                return
            for job in list(self._jobs):
                job.kill()
            if self._launcher.persistent and not self._gone:
                logger.info("capsulate: keeping capsule %s; it sleeps after %s idle minutes", self._capsule.id, self._launcher.idle_minutes)
            else:
                self._launcher.destroy(self._capsule.id)  # raises while the capsule may still be running
            self._closed = True
        self._launcher.close()
