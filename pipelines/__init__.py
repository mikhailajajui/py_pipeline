from .base import BasePipeline
from .address.pipeline import AddressPipeline

# Registry so `main.py` can dispatch pipelines by name.
PIPELINES = {
    "address": AddressPipeline,
}

__all__ = ["BasePipeline", "AddressPipeline", "PIPELINES"]
