import pytest
from jupyter_client.session import Session

from unrun import wire


@pytest.fixture
def session():
    return Session(key=b"k")


def test_round_trip_matches_jupyter_client(session):
    frames = session.serialize(session.msg("execute_request", {"code": "1+1"}))
    msg = wire.parse(frames)
    assert msg.header["msg_type"] == "execute_request"
    assert msg.content["code"] == "1+1"


def test_reply_is_accepted_by_jupyter_client(session):
    request = wire.parse(
        session.serialize(session.msg("execute_request", {"code": "x"}), ident=b"lab")
    )
    reply = wire.reply(request, "execute_reply", {"status": "ok"})
    idents, parts = session.feed_identities(wire.serialize(reply, b"k"))
    received = session.deserialize(parts)
    assert idents == [b"lab"]
    assert received["msg_type"] == "execute_reply"
    assert received["content"] == {"status": "ok"}
    assert received["parent_header"]["msg_id"] == request.header["msg_id"]
    assert received["header"]["session"] == request.header["session"]
    assert received["header"]["msg_id"] != request.header["msg_id"]


def test_buffers_pass_through_unchanged():
    data = b"\x00\xff" * 4096
    frames = [b"id", wire.DELIM, b"sig", b"{}", b"{}", b"{}", b"{}", data]
    msg = wire.parse(frames)
    assert msg.buffers == [data]
    assert wire.serialize(msg, b"k")[-1] == data


def test_only_messages_signed_with_the_key_count_as_signed(session):
    frames = session.serialize(session.msg("execute_request", {"code": "%unrun"}))
    changed = [frame.replace(b"%unrun", b"%tree") for frame in frames]
    assert wire.is_signed(frames, b"k")
    assert not wire.is_signed(frames, b"other")
    assert not wire.is_signed(changed, b"k")


def test_a_message_that_is_not_jupyters_is_not_signed():
    assert not wire.is_signed([b"id", b"hello"], b"k")
    assert not wire.is_signed([b"id", wire.DELIM], b"k")


def test_text_that_is_not_utf_8_can_be_read():
    frames = [wire.DELIM, b"sig", b"{}", b"{}", b"{}", b'{"text": "caf\xe9"}']
    assert wire.parse(frames).content["text"].startswith("caf")


def test_a_reply_that_was_cut_off_is_taken_from_the_next_one():
    """ipykernel sends the two as one message, when a stop comes as it sends the first."""
    cut = [b"lab", wire.DELIM, b"signature", b"{}"]
    whole = wire.serialize(wire.Msg([b"lab"], {}, {}, {}, {}), b"key")
    assert wire.unglued([*cut, b"me", *whole], b"me") == whole
    assert wire.unglued([*cut, b"me", *cut, b"me", *whole], b"me") == whole
    assert wire.unglued(whole, b"me") == whole
