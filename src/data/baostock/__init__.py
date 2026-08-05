"""Baostock raw-data ingestion foundation."""

from .client import BaostockClient, BaostockClientError

__all__ = ["BaostockClient", "BaostockClientError"]
