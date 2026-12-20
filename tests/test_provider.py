"""The provider as Hermes sees it: registration, classification, settings and health checks (no network)."""

from __future__ import annotations

from typing import Any

import pytest

import capsulate_plugin
from capsulate_plugin.provider import API_KEY_ENV, CapsulateProvider


class FakeContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or {}
        self.registered: list[Any] = []
        self.state = None

    def get_config(self, key: str, default: Any = None) -> Any:
        return self.config.get(key, default)

    def register_terminal_environment_provider(self, provider: Any) -> None:
        self.registered.append(provider)


def test_register_adds_one_backend_named_capsulate() -> None:
    ctx = FakeContext()
    capsulate_plugin.register(ctx)
    [provider] = ctx.registered
    assert provider.name == "capsulate"
    assert provider.display_name == "Capsulate"
    assert provider.is_remote and provider.is_container
    assert provider.session_isolated_when_nonpersistent
    assert provider.default_cwd == "/workspace"
    assert provider.strip_env_keys == frozenset({API_KEY_ENV})


def test_the_provider_passes_hermes_own_registry_checks() -> None:
    from agent.terminal_env_provider import TerminalEnvironmentProvider

    provider = CapsulateProvider()
    assert isinstance(provider, TerminalEnvironmentProvider)
    assert provider.name.isidentifier() and provider.name == provider.name.lower()


def test_health_needs_only_the_key_and_no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = CapsulateProvider()
    assert provider.is_available() is False
    assert provider.probe()[0] == "needs_setup"
    assert provider.check_requirements({}) is False
    assert provider.doctor_checks() == [(False, "Capsulate backend", f"({API_KEY_ENV} not set)")]
    assert any(API_KEY_ENV in line for line in provider.setup_instructions())
    monkeypatch.setenv(API_KEY_ENV, "cap_live_x")
    assert provider.is_available() is True
    assert provider.probe() == ("ready", "")
    assert provider.doctor_checks()[0][0] is True


def test_settings_have_defaults_and_bounds() -> None:
    assert CapsulateProvider().settings() == {
        "template": "ubuntu-22.04-headless",
        "size": "1c2g",
        "region": None,
        "persistent": False,
        "idle_minutes": 15,
        "base_url": None,
    }
    ctx = FakeContext({"template": " my-template ", "size": "2c4g", "persistent": "true", "idle_minutes": 1, "base_url": ""})
    s = CapsulateProvider(get_config=ctx.get_config).settings()
    assert (s["template"], s["size"], s["persistent"], s["idle_minutes"], s["base_url"]) == ("my-template", "2c4g", True, 5, None)
    assert CapsulateProvider(get_config=FakeContext({"idle_minutes": "x"}).get_config).settings()["idle_minutes"] == 15


def test_a_broken_config_read_falls_back_to_defaults() -> None:
    def broken(key: str, default: Any = None) -> Any:
        raise RuntimeError("config unreadable")

    assert CapsulateProvider(get_config=broken).settings()["template"] == "ubuntu-22.04-headless"


def test_create_environment_without_a_key_says_how_to_get_one() -> None:
    with pytest.raises(ValueError, match="CAPSULATE_API_KEY is not set"):
        CapsulateProvider().create_environment(cwd="/workspace", timeout=60)
