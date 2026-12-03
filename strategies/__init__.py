"""Reporting strategies used by the spending summary endpoint."""

from .tracking_periods import STRATEGIES, get_tracking_strategy

__all__ = ["STRATEGIES", "get_tracking_strategy"]
