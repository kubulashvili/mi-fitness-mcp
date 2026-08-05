import importlib
from datetime import UTC, datetime
from typing import Any, cast

from mi_fitness_mcp.adapters.mi_fitness_cloud import (
    _gen_nonce,
    _gen_signature,
    _gen_signed_nonce,
    _rc4_crypt,
)

xiaomi_crypto = cast(
    Any, importlib.import_module("mi_fitness_mcp.adapters.xiaomi_crypto")
)
generate_nonce = xiaomi_crypto.generate_nonce
generate_signature = xiaomi_crypto.generate_signature
generate_signed_nonce = xiaomi_crypto.generate_signed_nonce
rc4_crypt = xiaomi_crypto.rc4_crypt
serialize_encrypted_form = xiaomi_crypto.serialize_encrypted_form


NONCE = bytes.fromhex("00010203040506070000002a")
SIGNED_NONCE = bytes.fromhex(
    "a15ec3ba390c242aed22b789a0cef9daf58e4622c4f6c62618d6cc3cb83786c4"
)
API_PATH = "/app/v1/data/get_fitness_data_by_time"


def test_rc4_drop_1024_golden_vector_and_compat_wrapper():
    key = bytes(range(32))
    payload = b"xiaomi-wire-protocol"
    expected = bytes.fromhex("ce0131835d9ad18c36d39e531a260c06eeaac74f")

    assert rc4_crypt(key, payload) == expected
    assert _rc4_crypt(key, payload) == expected


def test_nonce_layout_golden_vector_with_injected_clock_and_random():
    nonce = generate_nonce(
        random_bytes=lambda size: bytes(range(size)),
        clock=lambda: datetime.fromtimestamp(42 * 60, UTC),
    )

    assert nonce == NONCE
    assert len(_gen_nonce()) == 12


def test_signed_nonce_and_signature_golden_vectors():
    signed_nonce = generate_signed_nonce(b"ssecurity-vector", NONCE)
    values = {"data": '{"start_time":1,"end_time":2,"key":"steps"}'}
    rc4_hash = generate_signature("POST", API_PATH, values, signed_nonce)
    encrypted = {
        "data": "g3vvfqg+813N5ohDgSOvbGz2M+0opF38V+qwdO9OVVMVxTFlJM+yD90CXg==",
        "rc4_hash__": "y3bsf6oBz2mKuNdQlTbbMRfBaeMPhWf0er3Tew==",
    }

    assert signed_nonce == SIGNED_NONCE
    assert _gen_signed_nonce(b"ssecurity-vector", NONCE) == SIGNED_NONCE
    assert rc4_hash == "3/pucMHk372v6/EqYR4jxUSeHuY="
    assert _gen_signature("POST", API_PATH, values, signed_nonce) == rc4_hash
    assert generate_signature("POST", API_PATH, encrypted, signed_nonce) == (
        "JMynzC0ejL760w9gb9wRbpyvQ34="
    )


def test_encrypted_form_serialization_is_stable():
    payload = {"start_time": 1, "end_time": 2, "key": "steps"}

    assert serialize_encrypted_form(
        "POST", API_PATH, payload, b"ssecurity-vector", NONCE
    ) == (
        "data=g3vvfqg%2B813N5ohDgSOvbGz2M%2B0opF38V%2BqwdO9OVVMVxTFlJM%2ByD90CXg%3D%3D"
        "&rc4_hash__=y3bsf6oBz2mKuNdQlTbbMRfBaeMPhWf0er3Tew%3D%3D"
        "&signature=JMynzC0ejL760w9gb9wRbpyvQ34%3D&_nonce=AAECAwQFBgcAAAAq"
    )
