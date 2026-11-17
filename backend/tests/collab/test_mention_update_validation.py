"""Regression coverage for mention intents shaped like real BlockNote updates.

The editor flow is reproduced with pycrdt so the validator sees the same Yjs
delta y-prosemirror emits: an empty block keeps a zero-length ``XmlText`` while
it is empty, the suggestion menu deletes the typed ``@`` trigger, and inserting
the mention at the block start rewrites the paragraph so that the zero-length
node is dropped.
"""

from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from app.collab.mentions import MentionRejected, validate_mention_update
from app.collab.protocol import MentionIntent

DOCUMENT_FRAGMENT = "document-store"


def _doc_with_paragraph(
    text: str = "", *, text_attributes: dict[str, object] | None = None
) -> Doc:
    doc = Doc()
    fragment = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    group = XmlElement("blockGroup")
    fragment.children.append(group)
    container = XmlElement("blockContainer", attributes={"id": "block-1"})
    group.children.append(container)
    paragraph = XmlElement("paragraph")
    container.children.append(paragraph)
    text_node = XmlText(text)
    paragraph.children.append(text_node)
    for key, value in (text_attributes or {}).items():
        text_node.attributes[key] = value
    return doc


def _paragraph_of(doc: Doc) -> XmlElement:
    fragment = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    return fragment.children[0].children[0].children[0]


def _intent(
    state: Doc,
    *,
    mutate,
    mention_id=None,
    recipient_id=None,
) -> MentionIntent:
    """Build the delta a fork of ``state`` would send for one mention."""
    mention_id = mention_id or uuid4()
    recipient_id = recipient_id or uuid4()
    fork = Doc()
    fork.apply_update(state.get_update())
    paragraph = _paragraph_of(fork)
    mutate(paragraph)
    paragraph.children.append(
        XmlElement(
            "mention",
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "Alice",
            },
        )
    )
    return MentionIntent(
        operation_id=uuid4(),
        operation_group_id=uuid4(),
        mention_id=mention_id,
        recipient_id=recipient_id,
        update=fork.get_update(state.get_state()),
    )


def _insert_at_block_start_with_empty_text(paragraph: XmlElement) -> None:
    # The trigger deletion leaves ``XmlText("")``; the mention insertion at
    # offset 0 makes y-prosemirror rewrite the paragraph without it.
    del paragraph.children[0]


def test_block_start_mention_replaces_the_empty_text_artifact():
    state = _doc_with_paragraph("")
    intent = _intent(state, mutate=_insert_at_block_start_with_empty_text)

    # This is the exact delta that used to fail update_changes_other_content.
    assert isinstance(validate_mention_update(state.get_update(), intent), int)

    committed = Doc()
    committed.apply_update(state.get_update())
    committed.apply_update(intent.update)
    paragraph = _paragraph_of(committed)
    assert [getattr(child, "tag", "text") for child in paragraph.children] == [
        "mention"
    ]


def test_empty_formatted_text_node_is_not_content():
    """Formatting attributes only apply to characters, never to a length of 0."""
    state = _doc_with_paragraph("", text_attributes={"bold": {}})
    intent = _intent(state, mutate=_insert_at_block_start_with_empty_text)

    assert isinstance(validate_mention_update(state.get_update(), intent), int)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda paragraph: paragraph.children[0].insert(0, "X"), id="insert"
        ),
        pytest.param(
            lambda paragraph: paragraph.children[0].__delitem__(0), id="delete"
        ),
    ],
)
def test_mention_update_still_rejects_visible_text_changes(mutate):
    state = _doc_with_paragraph("hello")
    intent = _intent(state, mutate=mutate)

    with pytest.raises(MentionRejected, match="update_changes_other_content"):
        validate_mention_update(state.get_update(), intent)
