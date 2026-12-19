from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.core.im_personal_conversation_migration import (
    DIRECT_PAIR_INDEX,
    SYSTEM_USER_INDEX,
    migrate_im_personal_conversations,
)
from app.core.timezone import now_utc
from app.models.asset import Asset, AssetScopeRef, AssetScopeType, AssetSource
from app.models.im import (
    ImConversation,
    ImConversationParticipant,
    ImConversationType,
    ImMessage,
    ImMessageStatus,
    ImMessageType,
)
from app.models.user import User


@pytest.mark.asyncio
async def test_migration_merges_team_scoped_conversations_and_drops_team_id() -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        alice = await User.create(
            id=uuid4(),
            username="alice",
            email="alice@example.test",
            hashed_password="x",
        )
        bob = await User.create(
            id=uuid4(), username="bob", email="bob@example.test", hashed_password="x"
        )
        conn = Tortoise.get_connection("default")
        await conn.execute_query("PRAGMA foreign_keys=OFF")
        await conn.execute_query("DROP TABLE im_conversations")
        await conn.execute_query(
            """
            CREATE TABLE im_conversations (
                id CHAR(36) NOT NULL PRIMARY KEY,
                team_id CHAR(36) NOT NULL,
                type VARCHAR(20) NOT NULL,
                user1_id CHAR(36),
                user2_id CHAR(36),
                last_message_content TEXT,
                last_message_at TIMESTAMP,
                latest_seq BIGINT NOT NULL DEFAULT 0,
                created_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP NOT NULL,
                CONSTRAINT uid_test UNIQUE (team_id, type, user1_id, user2_id)
            )
            """
        )
        await conn.execute_query("PRAGMA foreign_keys=ON")

        base = now_utc()
        sys_a, sys_b = uuid4(), uuid4()
        direct_a, direct_b = uuid4(), uuid4()
        rows = [
            (sys_a, uuid4(), "system", alice.id, None, base, base),
            (
                sys_b,
                uuid4(),
                "system",
                alice.id,
                None,
                base + timedelta(seconds=1),
                base,
            ),
            (direct_a, uuid4(), "direct", alice.id, bob.id, base, base),
            (
                direct_b,
                uuid4(),
                "direct",
                bob.id,
                alice.id,
                base + timedelta(seconds=1),
                base,
            ),
        ]
        for conv_id, team_id, conv_type, u1, u2, created, _updated in rows:
            await conn.execute_query(
                "INSERT INTO im_conversations "
                "(id, team_id, type, user1_id, user2_id, latest_seq, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                [
                    str(conv_id),
                    str(team_id),
                    conv_type,
                    str(u1),
                    str(u2) if u2 else None,
                    created.isoformat(),
                    created.isoformat(),
                ],
            )

        await ImConversationParticipant.create(
            conversation_id=sys_a, user_id=alice.id, last_read_seq=1, is_pinned=True
        )
        await ImConversationParticipant.create(
            conversation_id=sys_b, user_id=alice.id, last_read_seq=1, is_pinned=True
        )
        for conv_id in (direct_a, direct_b):
            for user_id in (alice.id, bob.id):
                await ImConversationParticipant.create(
                    conversation_id=conv_id, user_id=user_id, last_read_seq=0
                )

        await ImMessage.create(
            conversation_id=sys_a,
            client_msg_id="legacy-1",
            seq=1,
            msg_type=ImMessageType.SYSTEM_NOTICE,
            content="first",
            status=ImMessageStatus.NORMAL,
            created_at=base,
        )
        await ImMessage.create(
            conversation_id=sys_a,
            client_msg_id="legacy-2",
            seq=2,
            msg_type=ImMessageType.SYSTEM_NOTICE,
            content="duplicate",
            status=ImMessageStatus.NORMAL,
            created_at=base + timedelta(seconds=60),
        )
        await ImMessage.create(
            conversation_id=sys_b,
            client_msg_id="legacy-2",
            seq=1,
            msg_type=ImMessageType.SYSTEM_NOTICE,
            content="duplicate",
            status=ImMessageStatus.NORMAL,
            created_at=base + timedelta(seconds=30),
        )
        await ImMessage.create(
            conversation_id=sys_b,
            client_msg_id="legacy-3",
            seq=2,
            msg_type=ImMessageType.SYSTEM_NOTICE,
            content="latest",
            status=ImMessageStatus.NORMAL,
            created_at=base + timedelta(seconds=90),
        )
        for conv_id in (direct_a, direct_b):
            await ImMessage.create(
                conversation_id=conv_id,
                sender_id=alice.id,
                seq=1,
                msg_type=ImMessageType.TEXT,
                content="hello",
                status=ImMessageStatus.NORMAL,
                created_at=base,
            )

        asset = await Asset.create(
            id=uuid4(),
            team_id=None,
            storage_key=f"im/2026/01/{uuid4()}.png",
            original_filename="a.png",
            display_filename="a.png",
            content_type="image/png",
            size=1,
            checksum="x",
            source=AssetSource.UPLOAD,
        )
        ref = await AssetScopeRef.create(
            scope_type=AssetScopeType.IM_CONVERSATION,
            scope_id=direct_b,
            asset_id=asset.id,
            ref="abcd",
        )

        await migrate_im_personal_conversations()

        system_convs = await ImConversation.filter(
            type=ImConversationType.SYSTEM, user1_id=alice.id
        )
        assert len(system_convs) == 1
        system_conv = system_convs[0]
        assert system_conv.id == sys_a
        assert system_conv.latest_seq == 3
        system_messages = await ImMessage.filter(
            conversation_id=system_conv.id
        ).order_by("seq")
        assert [m.seq for m in system_messages] == [1, 2, 3]
        assert [m.client_msg_id for m in system_messages] == [
            "legacy-1",
            "legacy-2",
            "legacy-3",
        ]
        participant = await ImConversationParticipant.get(
            conversation_id=system_conv.id, user_id=alice.id
        )
        assert participant.last_read_seq == 2

        direct_convs = await ImConversation.filter(type=ImConversationType.DIRECT)
        assert len(direct_convs) == 1
        direct_conv = direct_convs[0]
        assert direct_conv.id == direct_a
        assert str(direct_conv.user1_id) < str(direct_conv.user2_id)
        direct_messages = await ImMessage.filter(
            conversation_id=direct_conv.id
        ).order_by("seq")
        assert [m.seq for m in direct_messages] == [1, 2]
        await ref.refresh_from_db()
        assert ref.scope_id == direct_conv.id

        _, columns = await conn.execute_query("PRAGMA table_info(im_conversations)")
        column_names = {
            row["name"] if isinstance(row, dict) else row[1] for row in columns
        }
        assert "team_id" not in column_names
        _, indexes = await conn.execute_query("PRAGMA index_list(im_conversations)")
        index_names = {
            row["name"] if isinstance(row, dict) else row[1] for row in indexes
        }
        assert DIRECT_PAIR_INDEX in index_names
        assert SYSTEM_USER_INDEX in index_names
    finally:
        await Tortoise.close_connections()
