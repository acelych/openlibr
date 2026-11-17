"""Public harness contracts, products and context serializer."""

from importlib import import_module

from .base import Harness
from .serializer import ContextSerializer


class HarnessProducts:
    """The harness package's explicit product-name mapping.

    Product entry modules are imported only when a product is resolved or
    enumerated, so importing the harness package does not load concrete
    products.
    """

    _products: dict[str, tuple[str, str] | type[Harness]] = {
        "native": (".entry", "NativeHarness"),
        "opencode": (".entry", "OpenCodeHarness"),
    }

    @classmethod
    def resolve(cls, name: str) -> type[Harness]:
        if not isinstance(name, str) or not name:
            raise KeyError(name)
        try:
            entry = cls._products[name]
        except KeyError:
            raise KeyError(name) from None
        if isinstance(entry, type):
            return entry
        module, attribute = entry
        return getattr(import_module(module, __package__), attribute)

    @classmethod
    def entries(cls) -> tuple[tuple[str, type[Harness]], ...]:
        return tuple(sorted(
            (name, cls.resolve(name)) for name in cls._products
        ))

    @classmethod
    def mapping(cls) -> dict[str, type[Harness]]:
        """Expose the explicit product-name mapping for config loading."""
        return {name: cls.resolve(name) for name in cls._products}


__all__ = [
    "ContextSerializer",
    "Harness",
    "HarnessProducts",
]
