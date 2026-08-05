import base64
import hashlib
import json
import os
import struct
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlencode


def rc4_crypt(key: bytes, payload: bytes) -> bytes:
    state = list(range(256))
    state_index = 0
    key_length = len(key)
    for index in range(256):
        state_index = (state_index + state[index] + key[index % key_length]) % 256
        state[index], state[state_index] = state[state_index], state[index]
    index = 0
    state_index = 0

    def next_byte() -> int:
        nonlocal index, state_index
        index = (index + 1) % 256
        state_index = (state_index + state[index]) % 256
        state[index], state[state_index] = state[state_index], state[index]
        return state[(state[index] + state[state_index]) % 256]

    for _ in range(1024):
        next_byte()
    return bytes(value ^ next_byte() for value in payload)


def generate_nonce(
    random_bytes: Callable[[int], bytes] = os.urandom,
    clock: Callable[[], datetime] = datetime.now,
) -> bytes:
    raw = bytearray(random_bytes(8))
    raw.extend(struct.pack(">I", int(clock().timestamp() // 60)))
    return bytes(raw)


def generate_signed_nonce(ssecurity: bytes, nonce: bytes) -> bytes:
    return hashlib.sha256(ssecurity + nonce).digest()


def generate_signature(
    method: str,
    path: str,
    values: dict[str, str],
    signed_nonce: bytes,
) -> str:
    base = method + "&" + path + "&data=" + values["data"]
    if "rc4_hash__" in values:
        base += "&rc4_hash__=" + values["rc4_hash__"]
    base += "&" + base64.b64encode(signed_nonce).decode()
    return base64.b64encode(hashlib.sha1(base.encode()).digest()).decode()


def serialize_encrypted_form(
    method: str,
    path: str,
    payload: dict[str, Any],
    ssecurity: bytes,
    nonce: bytes,
) -> str:
    signed_nonce = generate_signed_nonce(ssecurity, nonce)
    form = {"data": json.dumps(payload, separators=(",", ":"))}
    form["rc4_hash__"] = generate_signature(method, path, form, signed_nonce)
    encrypted = {
        key: base64.b64encode(rc4_crypt(signed_nonce, value.encode())).decode()
        for key, value in form.items()
    }
    encrypted["signature"] = generate_signature(method, path, encrypted, signed_nonce)
    encrypted["_nonce"] = base64.b64encode(nonce).decode()
    return urlencode(encrypted)
