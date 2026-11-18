"""The configuration source bound by the monitor and its cache invalidation."""

from __future__ import annotations

from openlibr.config import Config

from ..monitor import ApiError, MonitorService
from ..runs import ConfigBinding
from .messages import MessageSanitizer


class ConfigurationState:
    """Read the bound configuration and invalidate the monitor after writes."""

    def __init__(self, monitor: MonitorService) -> None:
        self._monitor = monitor

    def binding(self) -> ConfigBinding:
        return self._monitor.binding()

    @property
    def implementations(self) -> dict[str, type] | None:
        return self._monitor.implementations

    def readBinding(self) -> ConfigBinding:
        binding = self.binding()
        if not binding.available and not binding.missing:
            raise ApiError(
                422,
                MessageSanitizer.sanitize(
                    binding.error or "The OpenLibr configuration is invalid",
                ),
            )
        return binding

    def safeConfig(self, binding: ConfigBinding) -> Config:
        if binding.config is not None:
            return binding.config
        return Config(
            binding.path, Config.defaults(self.implementations),
            implementations=self.implementations,
        )

    def invalidate(self) -> None:
        self._monitor.invalidateAll()
