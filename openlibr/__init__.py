"""OpenLibr knowledge management package."""

__all__ = ["Config"]


def __getattr__(name: str):
    if name == "Config":
        from .config import Config

        globals()[name] = Config
        return Config
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
