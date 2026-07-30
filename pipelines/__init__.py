"""Pipeline registry.

Imports are deferred to first attribute access (PEP 562) rather than run at
module level. A leaf module like `pipelines.address.distance` is pure numpy, but
importing it also executes this file, and an eager `from .base import
BasePipeline` here reaches `utils.database` and its SQL Server driver. That made
`import pipelines.address.distance` fail on any machine that cannot install
`mssql-python` — including macOS, where no wheel is published — and took the
whole test suite down with it.

`main.py`'s `from pipelines import PIPELINES` is unaffected: PEP 562 covers the
`from ... import ...` form, and each name is cached into globals on first use.
"""
__all__ = ["BasePipeline", "AddressPipeline", "PIPELINES"]


def __getattr__(name):
    if name == "BasePipeline":
        from .base import BasePipeline
        globals()["BasePipeline"] = BasePipeline
        return BasePipeline
    if name in ("AddressPipeline", "PIPELINES"):
        from .address.pipeline import AddressPipeline
        globals()["AddressPipeline"] = AddressPipeline
        # Registry so `main.py` can dispatch pipelines by name.
        globals()["PIPELINES"] = {"address": AddressPipeline}
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
