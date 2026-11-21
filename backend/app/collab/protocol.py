"""Colsland collaboration wire protocol and Yjs update helpers.

The y-websocket protocol only distinguishes ``SYNC_STEP1``, ``SYNC_STEP2`` and
``SYNC_UPDATE``. None of those prove who produced the structs inside a payload:
a client may reply to a sync step with its whole state, and
``Y.encodeStateAsUpdate`` happily includes structs authored by other clients.
We therefore add one application-level sync subtype, a *local transaction*,
that a client only uses for an update containing its own local structs. The
server still validates the payload's Yjs client ids against per-document
client-id bindings before marking the event as attributable.

A second subtype, *operation group*, carries the same local-transaction
payload together with the UUID of the client-side editing session. Consecutive
local transactions of one uninterrupted editing session share a group id, so
history can fold a burst of keystrokes into one logical operation. The group
id never grants attribution: it is only persisted for an update whose client
ids were already verified.

An application-level mention-intent subtype carries one user-selected mention
and its isolated update. The server writes that update and a durable delivery
event together before acknowledging it or broadcasting the update. Ordinary
sync frames never carry mention intent.
"""

from __future__ import annotations


from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from pycrdt import YMessageType, get_state, read_message, write_message


class YUpdateSource(str, Enum):
    """How an update row entered the log.

    ``None`` on a stored row means the row predates provenance tracking and
    must be treated as unknown.
    """

    LOCAL_TRANSACTION = "local_transaction"
    SYNC_UPDATE = "sync_update"
    SYNC_STEP2 = "sync_step2"
    # A handshake/relay payload that actually introduced new structs. Unlike a
    # plain duplicate handshake, this carries real content (for example a
    # client that reloaded and pushed its state), so it belongs in history.
    SYNC_CONTENT = "sync_content"


# Sync subtype used by clients to declare "this update only contains my own
# local structs". Yjs reserves 0, 1 and 2; 3 is otherwise unhandled.
LOCAL_TRANSACTION_SUBTYPE = 3

# Sync subtype used for a local transaction that also declares the editing
# session it belongs to. The payload is ``16 raw UUID bytes + Yjs update``.
OPERATION_GROUP_SUBTYPE = 4
OPERATION_GROUP_ID_LENGTH = 16

MENTION_INTENT_SUBTYPE = 5
MENTION_ACK_SUBTYPE = 6
MENTION_INTENT_FIXED_LENGTH = 64

# Same-socket ordering barrier for a leave-block notification release. Yjs
# delete sets do not advance a state vector, so only frame ordering proves a
# deletion was persisted. The server processes one connection's frames in
# order and acknowledges the barrier after every preceding frame is stored.
MENTION_BARRIER_SUBTYPE = 7
MENTION_BARRIER_ACK_SUBTYPE = 8
MENTION_BARRIER_ID_LENGTH = 16


@dataclass(frozen=True, slots=True)
class MentionIntent:
    operation_id: UUID
    operation_group_id: UUID
    mention_id: UUID
    recipient_id: UUID
    update: bytes


class MentionOperationConflict(ValueError):
    """An operation or mention id was replayed with different contents."""


def create_mention_intent_message(
    *,
    operation_id: UUID,
    operation_group_id: UUID,
    mention_id: UUID,
    recipient_id: UUID,
    update: bytes,
) -> bytes:
    """Frame one isolated mention update with stable retry identifiers."""
    return (
        bytes([YMessageType.SYNC, MENTION_INTENT_SUBTYPE])
        + operation_id.bytes
        + operation_group_id.bytes
        + mention_id.bytes
        + recipient_id.bytes
        + write_message(update)
    )


def split_mention_intent_payload(payload: bytes) -> MentionIntent | None:
    """Decode a fixed identity header and exactly one length-prefixed update."""
    if len(payload) <= MENTION_INTENT_FIXED_LENGTH:
        return None
    try:
        length, position = _read_var_uint(payload, MENTION_INTENT_FIXED_LENGTH)
        end = position + length
        if end != len(payload):
            return None
        return MentionIntent(
            operation_id=UUID(bytes=payload[:16]),
            operation_group_id=UUID(bytes=payload[16:32]),
            mention_id=UUID(bytes=payload[32:48]),
            recipient_id=UUID(bytes=payload[48:64]),
            update=bytes(payload[position:end]),
        )
    except (IndexError, ValueError):
        return None


def create_mention_ack_message(
    operation_id: UUID, *, update: bytes | None = None, error_code: int = 0
) -> bytes:
    """Frame a durable acceptance with its update, or a permanent rejection."""
    if update is not None:
        return (
            bytes([YMessageType.SYNC, MENTION_ACK_SUBTYPE])
            + operation_id.bytes
            + b"\x01"
            + write_message(update)
        )
    if not 0 < error_code < 256:
        raise ValueError("mention ACK error code must fit one byte")
    return (
        bytes([YMessageType.SYNC, MENTION_ACK_SUBTYPE])
        + operation_id.bytes
        + b"\x00"
        + bytes([error_code])
    )


def create_mention_barrier_message(mention_id: UUID) -> bytes:
    """Frame a same-socket durability barrier for one pending mention."""
    return bytes([YMessageType.SYNC, MENTION_BARRIER_SUBTYPE]) + mention_id.bytes


def split_mention_barrier_payload(payload: bytes) -> UUID | None:
    """Decode the fixed 16-byte mention id of a barrier frame."""
    if len(payload) != MENTION_BARRIER_ID_LENGTH:
        return None
    return UUID(bytes=payload)


def _write_var_uint(value: int) -> bytes:
    """Yjs varUint encoding (7 bits per byte, little-endian)."""
    encoded = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            encoded.append(chunk | 0x80)
        else:
            encoded.append(chunk)
            return bytes(encoded)


def create_mention_barrier_ack_message(mention_id: UUID, *, durable: bool) -> bytes:
    """Acknowledge a durability barrier (``durable=False`` means unavailable)."""
    return (
        bytes([YMessageType.SYNC, MENTION_BARRIER_ACK_SUBTYPE])
        + mention_id.bytes
        + (b"\x01" if durable else b"\x00")
    )


def create_local_transaction_message(update: bytes) -> bytes:
    """Frame a client update as an explicit local transaction."""
    return bytes([YMessageType.SYNC, LOCAL_TRANSACTION_SUBTYPE]) + write_message(update)


def create_operation_group_message(group_id: UUID, update: bytes) -> bytes:
    """Frame a local transaction together with its editing-session group.

    Wire layout after the two sync bytes is ``16 raw UUID bytes`` followed by
    the ordinary length-delimited Yjs update (``varUint8Array``)::

        [0x00 SYNC][0x04][16 group bytes][varUint len][Yjs update]
    """
    return (
        bytes([YMessageType.SYNC, OPERATION_GROUP_SUBTYPE])
        + group_id.bytes
        + write_message(update)
    )


def split_operation_group_payload(payload: bytes) -> tuple[UUID, bytes] | None:
    """Split bytes after the two-frame header into ``(group_id, Yjs update)``.

    ``payload`` is the raw frame body, not a length-delimited blob. ``None``
    means the body is shorter than the group id or the update length prefix is
    malformed. The update may be empty, which callers treat like any other
    empty update.
    """
    if len(payload) < OPERATION_GROUP_ID_LENGTH:
        return None
    try:
        update = read_message(payload[OPERATION_GROUP_ID_LENGTH:])
    except Exception:
        return None
    return UUID(bytes=bytes(payload[:OPERATION_GROUP_ID_LENGTH])), update


def _read_var_uint(data: bytes, position: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, position
        shift += 7


def _decode_state_vector(state: bytes) -> list[int]:
    """Return the Yjs client ids encoded in a state vector."""
    position = 0
    count, position = _read_var_uint(state, position)
    client_ids: list[int] = []
    for _ in range(count):
        client_id, position = _read_var_uint(state, position)
        _clock, position = _read_var_uint(state, position)
        client_ids.append(client_id)
    return client_ids


def state_vector_client_ids(state: bytes) -> list[int]:
    """Return the client ids in an encoded Yjs state vector."""
    try:
        return sorted(set(_decode_state_vector(state)))
    except Exception:
        return []


def _decode_state_vector_clocks(state: bytes) -> dict[int, int]:
    position = 0
    count, position = _read_var_uint(state, position)
    clocks: dict[int, int] = {}
    for _ in range(count):
        client_id, position = _read_var_uint(state, position)
        clock, position = _read_var_uint(state, position)
        clocks[client_id] = clock
    return clocks


def introduces_new_structs(update: bytes, current_state: bytes) -> bool:
    """Whether ``update`` adds structs the document did not have yet.

    A sync step reply normally repeats state the server already stores; such a
    payload is transport noise. A reloaded client can instead push content that
    was never sent as a local transaction, and that must not disappear from
    history. Only struct clocks are compared here; new deletions without new
    structs are rare and stay classified as transport.
    """
    try:
        incoming = _decode_state_vector_clocks(get_state(update))
        current = _decode_state_vector_clocks(current_state)
    except Exception:
        return False
    return any(
        clock > current.get(client_id, 0) for client_id, clock in incoming.items()
    )


def _v1_update_header(update: bytes) -> tuple[int, int | None] | None:
    """Read ``(numClients, firstClient)`` from a v1 update header.

    Yjs v1 updates start with the number of client blocks; each block starts
    with ``numStructs``, ``client`` and ``clock``. The first block header is
    available without decoding any struct body, which is exactly what a local
    delta needs. Returns ``None`` when the header cannot be parsed.
    """
    try:
        position = 0
        num_clients, position = _read_var_uint(update, position)
        if num_clients == 0:
            return 0, None
        num_structs, position = _read_var_uint(update, position)
        client, position = _read_var_uint(update, position)
        clock, position = _read_var_uint(update, position)
        if client > 2**53 - 1 or clock > 2**53 - 1:
            return None
        return num_clients, (client if num_structs else None)
    except (IndexError, ValueError):
        return None


def update_client_ids(update: bytes) -> list[int] | None:
    """List every Yjs client id whose structs appear in ``update``.

    ``pycrdt.get_state`` only reports structs that integrate immediately, so a
    delta that appends after an earlier struct by the same client (a normal
    keystroke) decodes to an empty state vector even though it clearly carries
    that client's struct. The v1 block header is therefore authoritative for
    the single-block case; multi-block updates fall back to ``get_state`` and
    are only trusted when every declared block integrated.

    An empty list means the payload decoded successfully but carries no
    structs (a delete-set-only update). ``None`` means the payload could not
    be decoded or its block set is ambiguous, and is therefore unverifiable.
    """
    try:
        integrated = sorted(set(_decode_state_vector(get_state(update))))
    except Exception:
        return None

    header = _v1_update_header(update)
    if header is None:
        # Unknown/foreign encoding. Trust get_state only if it saw structs;
        # we cannot prove the block count.
        return integrated or None
    num_clients, first_client = header
    if num_clients == 0:
        return []
    if num_clients == 1:
        if first_client is None:
            return []
        if integrated and integrated != [first_client]:
            # Header and decoder disagree: not a plain v1 single-client delta.
            return None
        return [first_client]
    if len(integrated) == num_clients:
        return integrated
    # At least one block did not integrate, so its client id is unknowable
    # from get_state. Refuse to attribute a partially decoded payload.
    return None
