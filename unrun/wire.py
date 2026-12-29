import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

DELIM = b"<IDS|MSG>"


@dataclass
class Msg:
    idents: list[bytes]
    header: dict
    parent_header: dict
    metadata: dict
    content: dict
    buffers: list[bytes] = field(default_factory=list)


def parse(frames: list[bytes]) -> Msg:
    at = frames.index(DELIM)
    # Output need not be UTF-8: a kernel can print any file name.
    texts = [frame.decode("utf-8", "replace") for frame in frames[at + 2 : at + 6]]
    parts = [json.loads(text) for text in texts]
    return Msg(frames[:at], *parts, frames[at + 6 :])


def unglued(frames: list[bytes], identity: bytes) -> list[bytes]:
    """The last message in these. A stop that comes as ipykernel sends a reply cuts it
    off, and the next one is glued to what was sent. Each starts with who it is for."""
    while identity in frames:
        frames = frames[frames.index(identity) + 1 :]
    return frames


def is_signed(frames: list[bytes], key: bytes) -> bool:
    if DELIM not in frames:
        return False
    signature, *rest = frames[frames.index(DELIM) + 1 :] or [b""]
    return hmac.compare_digest(signature, _sign(rest[:4], key))


def serialize(msg: Msg, key: bytes) -> list[bytes]:
    dicts = (msg.header, msg.parent_header, msg.metadata, msg.content)
    parts = [json.dumps(part).encode() for part in dicts]
    return [*msg.idents, DELIM, _sign(parts, key), *parts, *msg.buffers]


def reply(to: Msg, msg_type: str, content: dict) -> Msg:
    header = {
        **to.header,
        "msg_id": uuid.uuid4().hex,
        "msg_type": msg_type,
        "date": datetime.now(timezone.utc).isoformat(),
    }
    return Msg(to.idents, header, to.header, {}, content)


def _sign(parts: list[bytes], key: bytes) -> bytes:
    return hmac.new(key, b"".join(parts), hashlib.sha256).hexdigest().encode()
