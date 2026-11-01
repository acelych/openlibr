"""Expose real loopback model servers to native harness tests."""

import pytest

from .support import ModelServer


@pytest.fixture
def modelServer():
    servers = []

    def factory(respond):
        value = ModelServer(respond)
        value.__enter__()
        servers.append(value)
        return value

    yield factory
    for value in servers:
        value.__exit__(None, None, None)
