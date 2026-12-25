"""Adapters public API."""
from .hosts import HOST_ADAPTERS, HostAdapter, get_adapter

__all__ = ["HOST_ADAPTERS", "HostAdapter", "get_adapter"]
