"""The ``capsulate`` terminal backend provider: settings, health checks and environment creation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from agent.terminal_env_provider import TerminalEnvironmentProvider

logger = logging.getLogger(__name__)

API_KEY_ENV = "CAPSULATE_API_KEY"
DEFAULT_TEMPLATE = "ubuntu-22.04-headless"
#: The size of a new capsule when none is set: the API requires one, and every plan runs this one.
DEFAULT_SIZE = "1c2g"
DEFAULT_IDLE_MINUTES = 15
SIGNUP_URL = "https://capsulate.dev"
DOCS_URL = "https://capsulate.dev/docs"
#: Where commands start; made in each new capsule.
WORKSPACE = "/workspace"


def _api_key() -> str:
    """The Capsulate API key of the active profile, through Hermes's secret scope."""
    from agent.secret_scope import get_secret

    return (get_secret(API_KEY_ENV) or "").strip()


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


class CapsulateProvider(TerminalEnvironmentProvider):
    """Capsulate: each Hermes task gets its own capsule, reached over HTTPS with the team's API key."""

    # Commands run in the capsule's own filesystem and kernel, not on this machine.
    is_remote = True
    is_container = True
    # With container_persistent: false each session gets its own capsule.
    session_isolated_when_nonpersistent = True

    def __init__(self, get_config: Callable[..., Any] | None = None, get_state: Callable[[], Any] | None = None) -> None:
        self._get_config = get_config
        self._get_state = get_state

    # --- identity ---------------------------------------------------------------

    @property
    def name(self) -> str:
        return "capsulate"

    @property
    def display_name(self) -> str:
        return "Capsulate"

    @property
    def description(self) -> str:
        return "Run commands in a Capsulate capsule, a cloud virtual machine with its own kernel."

    @property
    def env_description(self) -> str:
        return "a Capsulate capsule (a Linux virtual machine)"

    @property
    def default_cwd(self) -> str | None:
        return WORKSPACE

    @property
    def strip_env_keys(self) -> frozenset[str]:
        return frozenset({API_KEY_ENV})

    # --- settings ---------------------------------------------------------------

    def setting(self, key: str, default: Any = None) -> Any:
        if self._get_config is None:
            return default
        try:
            value = self._get_config(key, default)
        except Exception:  # a broken config read must not break a UI paint
            return default
        return default if value is None else value

    def settings(self) -> dict[str, Any]:
        idle = _as_int(self.setting("idle_minutes", DEFAULT_IDLE_MINUTES), DEFAULT_IDLE_MINUTES)
        return {
            "template": str(self.setting("template", DEFAULT_TEMPLATE) or DEFAULT_TEMPLATE).strip(),
            "size": str(self.setting("size", "") or "").strip() or DEFAULT_SIZE,
            "region": str(self.setting("region", "") or "").strip() or None,
            "persistent": _as_bool(self.setting("persistent", False)),
            "idle_minutes": min(1440, max(5, idle)),
            "base_url": str(self.setting("base_url", "") or "").strip() or None,
        }

    def state(self) -> Any:
        if self._get_state is None:
            return None
        try:
            return self._get_state()
        except Exception:
            return None

    # --- health (no network calls) ----------------------------------------------

    def is_available(self) -> bool:
        try:
            return bool(_api_key())
        except Exception:
            return False

    def check_requirements(self, config: dict[str, Any]) -> bool:
        if self.is_available():
            return True
        logger.error(
            "capsulate backend selected but %s is not set for this profile. Create a key at %s "
            "(Settings, API & Keys) and add it to this profile's .env (or its secret source).",
            API_KEY_ENV,
            SIGNUP_URL,
        )
        return False

    def probe(self) -> tuple[str, str]:
        if self.is_available():
            return ("ready", "")
        return ("needs_setup", f"Set {API_KEY_ENV} (create a key at {SIGNUP_URL}).")

    def setup_instructions(self) -> list[str]:
        lines = []
        if not self.is_available():
            lines.append(
                f"Set {API_KEY_ENV} to a Capsulate API key from {SIGNUP_URL} (Settings, API & Keys). "
                "Linux capsules need no invite and no card; on the Free plan a capsule ends at minute 60 and "
                "the backend starts a new one."
            )
        lines.append(
            f"Template: {self.settings()['template']} (change it with "
            "`hermes config set plugins.entries.capsulate.settings.template <template>`)."
        )
        lines.append(f"Docs: {DOCS_URL}")
        return lines

    def doctor_checks(self) -> list[tuple[bool, str, str]]:
        ok = self.is_available()
        return [(ok, "Capsulate backend", "(API key set)" if ok else f"({API_KEY_ENV} not set)")]

    # --- environments -------------------------------------------------------------

    def create_environment(
        self,
        *,
        cwd: str,
        timeout: int,
        task_id: str = "default",
        image: str | None = None,
        container_config: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        from .environment import CapsulateEnvironment, Launcher

        api_key = _api_key()
        if not api_key:
            raise ValueError(
                f"{API_KEY_ENV} is not set for this profile: add it to this profile's .env (or its secret source). "
                f"Create a key at {SIGNUP_URL}."
            )
        s = self.settings()
        cc = container_config or {}
        keep = s["persistent"] and _as_bool(cc.get("container_persistent", True))
        launcher = Launcher(
            api_key=api_key,
            base_url=s["base_url"],
            template=(image or "").strip() or s["template"],
            size=s["size"],
            region=s["region"],
            persistent=keep,
            idle_minutes=s["idle_minutes"],
            state=self.state() if keep else None,
            task_id=task_id,
        )
        return CapsulateEnvironment(launcher=launcher, cwd=cwd, timeout=timeout, workspace=WORKSPACE)
