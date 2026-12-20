"""Test setup: import the plugin folder as the package ``capsulate_plugin``, as Hermes imports a folder plugin.

Hermes core (``agent``, ``tools``) must be importable: run in an environment with hermes-agent installed. Nothing here
reaches the network: Capsulate is replaced by ``fake_api.FakeApi``, which runs each exec on this machine.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

PACKAGE = "capsulate_plugin"
ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent

sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != ROOT]
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))


def _load_plugin_package() -> Any:
    if PACKAGE in sys.modules:
        return sys.modules[PACKAGE]
    spec = importlib.util.spec_from_file_location(PACKAGE, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)
    return module


_load_plugin_package()


@pytest.fixture(autouse=True)
def _hermes_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Path:
    """Every test gets its own Hermes home; outside the live tests there is no real Capsulate key.

    The live tests keep the key in the environment only: it is never a fixture value or a function argument, which
    pytest would print in a failure's traceback."""
    home = tmp_path / "hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    if request.node.get_closest_marker("live"):
        return home
    for name in ("CAPSULATE_API_KEY", "CAPSULATE_BASE_URL", "CAPSULATE_TEAM_ID", "CAPSULATE_TOKEN", "CAPSULATE_ALLOW_INSECURE_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return home


class DictState:
    """Stands in for Hermes's PluginState (get and set of JSON values)."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """A stand-in Capsulate API; every client the plugin builds talks to it."""
    import fake_api

    from capsulate_plugin import environment

    fake = fake_api.FakeApi()

    def client(api_key: str, base_url: str | None = None, **kwargs: Any) -> Any:
        assert api_key == fake_api.KEY
        assert kwargs == {"allow_insecure_base_url": False}
        return fake.client()

    monkeypatch.setattr(environment, "Capsulate", client)
    monkeypatch.setenv("CAPSULATE_API_KEY", fake_api.KEY)
    yield fake


class RepoRootIsNotATestPackage:
    """The plugin folder is a package with relative imports; collect it as a plain folder."""

    @pytest.hookimpl(tryfirst=True)
    def pytest_collect_directory(self, path: Path, parent: Any) -> Any:
        if Path(path).resolve() == ROOT:
            return pytest.Dir.from_parent(parent, path=path)
        return None


def pytest_configure(config: pytest.Config) -> None:
    if not config.pluginmanager.has_plugin("capsulate-plugin-root"):
        config.pluginmanager.register(RepoRootIsNotATestPackage(), "capsulate-plugin-root")
