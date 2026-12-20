# Contributing to the Capsulate backend for Hermes Agent

This repository is published from Capsulate's main repository, where the plugin is developed and tested with the
Capsulate API it calls. Issues and pull requests here are welcome: a maintainer applies an accepted change there and
it comes back here with the next sync, credited to you.

## Set up a checkout

The tests import Hermes itself, so they run in an environment with Hermes Agent installed (Python 3.14 for current
Hermes). From a Hermes checkout:

```sh
python3.14 -m venv .venv
. .venv/bin/activate
pip install -e /path/to/hermes-agent 'capsulate>=0.1.1,<0.2' pytest mypy ruff
```

## Change the plugin

- `plugin.yaml` is the manifest: the backend, its settings (`config_schema`) and its one Python dependency.
- `__init__.py` registers the provider with `ctx.register_terminal_environment_provider`.
- `provider.py` is the provider: classification (remote, container, session isolation), settings, health checks
  without network calls, and `create_environment`.
- `environment.py` is the session: a `BaseEnvironment` whose `_run_bash` runs Hermes's script as a job in the capsule
  and hands Hermes a process-shaped handle; launching, waking, replacing and removing capsules.
- `_shell.py` runs commands as jobs inside a capsule: one exec call starts a job and waits up to 60 seconds, longer
  jobs are checked on in further calls, a timeout stops the whole process group, and a call the network dropped is
  checked before anything runs again, so a command never runs twice. Large commands, stdin, output and files go
  through the files API. Capsulate keeps one copy of this module for all its Python integrations; change it there.
- `tests/fake_api.py` is a stand-in for the Capsulate API that runs each exec on this machine.

## Run checks

```sh
ruff check . && ruff format --check .
rm -rf .mypy-path && mkdir -p .mypy-path/capsulate_plugin
for f in __init__ provider environment _shell; do ln -s ../../$f.py .mypy-path/capsulate_plugin/$f.py; done
MYPYPATH=.mypy-path mypy -p capsulate_plugin
pytest
hermes plugins validate .
```

| Test | What it proves |
|---|---|
| `tests/test_provider.py` | registration, classification, settings, health checks without a key or network |
| `tests/test_environment.py` | Hermes's own `execute()`, shell snapshot and file tools on the stand-in API: output and exit codes, cwd and variables across commands, stdin, timeouts, stopping, large output and files, replacing an ended capsule, persistent capsules |
| `tests/test_live.py` (live) | the same path against Capsulate itself |

## Live check

Launches one small Linux capsule for a few minutes (a few credits) and removes it. Use a development team's key:

```sh
CAPSULATE_LIVE=1 CAPSULATE_API_KEY=... pytest tests/test_live.py -v -s
```

Optional: `CAPSULATE_LIVE_TEMPLATE` (default `ubuntu-22.04-headless`) and `CAPSULATE_BASE_URL`. It prints each capsule
it launches and removes, and never prints the key.

## Release

Set the new version in `plugin.yaml`, `__init__.py` and `pyproject.toml`, add its section to `CHANGELOG.md`, and tag
the commit on `main` as `v<version>`. Hermes installs from the repository; the plugin catalog pins a commit.
