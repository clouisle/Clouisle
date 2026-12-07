"""Task-local collaboration context.

The socket owner is the *sender* of a frame, never automatically its author:
provenance is decided after validating an explicit local transaction.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any
from uuid import UUID

# ``YRoom.on_message`` receives only the raw bytes, while each connection is
# served in its own task. ``AuthorizedChannel.recv`` sets this immediately
# before the message is processed, so the room knows which socket sent the
# frame without relying on a shared mutable "last sender" field.
current_connection_user_id: ContextVar[UUID | None] = ContextVar(
    "collab_current_connection_user_id", default=None
)

# Identity of the socket that delivered the current frame. A group is owned by
# its user, but the server still observes which connection is currently using
# it: a new connection of the same user may retransmit an old group after a
# reconnect, while another user can never take it over.
current_connection_id: ContextVar[UUID | None] = ContextVar(
    "collab_current_connection_id", default=None
)

# The channel that is currently delivering the frame. Persistence failures
# must close *that* socket so the client knows its edit was not accepted and
# can retry, instead of silently continuing with an unpersisted update.
current_channel: ContextVar[Any | None] = ContextVar(
    "collab_current_channel", default=None
)
