"""Tests for strict per-user conversation isolation and privacy controls."""

from __future__ import annotations

from qryvix.storage import ConversationStore, hash_user_namespace, scoped_thread_id


def test_user_namespace_hashes_and_thread_ids_are_isolated() -> None:
    h_a = hash_user_namespace("alice@example.com")
    h_b = hash_user_namespace("bob@example.com")
    assert h_a != h_b
    assert "alice" not in h_a
    assert scoped_thread_id("alice", "c1") != scoped_thread_id("bob", "c1")


def test_users_cannot_list_read_or_delete_each_others_chats(
    conversation_store: ConversationStore,
) -> None:
    chat_a = conversation_store.create_chat("user_a", "Alice private Q2 revenue")
    conversation_store.append_message("user_a", chat_a, "user", "What is Alice secret query?")
    conversation_store.append_message("user_a", chat_a, "assistant", "Revenue was 254,356.02")

    chat_b = conversation_store.create_chat("user_b", "Bob public test")
    conversation_store.append_message("user_b", chat_b, "user", "Hello")

    assert len(conversation_store.list_chats("user_a")) == 1
    assert len(conversation_store.list_chats("user_b")) == 1

    # Bob CANNOT inspect Alice's chat even if he guesses chat_id
    assert conversation_store.get_chat("user_b", chat_a) is None
    assert conversation_store.get_messages("user_b", chat_a) == []

    # Bob CANNOT delete Alice's chat
    assert conversation_store.delete_chat("user_b", chat_a) is False
    assert conversation_store.get_chat("user_a", chat_a) is not None

    # Alice can purge only her own chats
    purged = conversation_store.delete_all_user_chats("user_a")
    assert purged == 1
    assert conversation_store.list_chats("user_a") == []
    assert len(conversation_store.list_chats("user_b")) == 1


def test_corrupt_metadata_json_recovers_gracefully(
    conversation_store: ConversationStore,
) -> None:
    cid = conversation_store.create_chat("user_x", "Test")
    conversation_store.append_message("user_x", cid, "assistant", "ok")
    # Inject invalid JSON directly
    with conversation_store._connect() as conn:
        conn.execute("UPDATE messages SET metadata_json = '{bad json' WHERE chat_id = ?", (cid,))
    msgs = conversation_store.get_messages("user_x", cid)
    assert len(msgs) == 1
    assert msgs[0]["metadata"] == {}
