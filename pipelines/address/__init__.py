"""Address pipeline package.

`AddressPipeline` is exposed lazily for the same reason as in
`pipelines/__init__.py`: importing a pure leaf module such as `.distance` must
not pull in the database layer.
"""
__all__ = ["AddressPipeline"]


def __getattr__(name):
    if name == "AddressPipeline":
        from .pipeline import AddressPipeline
        globals()["AddressPipeline"] = AddressPipeline
        return AddressPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
