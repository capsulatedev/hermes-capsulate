"""capsulate: a Hermes Agent terminal backend that runs commands in a Capsulate capsule (a KVM virtual machine).

Select it with ``hermes config set terminal.backend capsulate`` and set ``CAPSULATE_API_KEY``.
README.md says what it sends over the network and what it stores.
"""

from __future__ import annotations

import logging
from typing import Any

from .provider import CapsulateProvider

__version__ = "0.1.0"

logger = logging.getLogger(__name__)


def register(ctx: Any) -> None:
    """Register the capsulate terminal backend on Hermes's public plugin seam."""
    provider = CapsulateProvider(get_config=getattr(ctx, "get_config", None), get_state=lambda: getattr(ctx, "state", None))
    ctx.register_terminal_environment_provider(provider)
    logger.debug("capsulate: registered terminal backend %r", provider.name)
