"""Durable state machine for Colsland document mention notifications.

The event row is shared by the collaboration WebSocket (barrier + intent),
the HTTP activity/release signals and the Celery delivery worker, so the
allowed states and their terminal set live in one importable module.
"""

from __future__ import annotations

EVENT_STATUS_PENDING = "pending"
EVENT_STATUS_PROCESSING = "processing"
EVENT_STATUS_DISPATCHING = "dispatching"
EVENT_STATUS_DELIVERED = "delivered"
EVENT_STATUS_CANCELLED = "cancelled"
EVENT_STATUS_FAILED = "failed"

TERMINAL_STATUSES = frozenset(
    {EVENT_STATUS_DELIVERED, EVENT_STATUS_CANCELLED, EVENT_STATUS_FAILED}
)
