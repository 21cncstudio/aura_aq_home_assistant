# SPDX-FileCopyrightText: 2018-2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
"""Client subset adapted from ESP-IDF v6.1 esp_prov security2.py and srp6a.py."""

from hashlib import sha512
from hmac import compare_digest
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PRIME = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA6"
    "3B139B22514A08798E3404DDEF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245"
    "E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F241"
    "17C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5"
    "F83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C0"
    "8CA18217C32905E462E36CE3BE39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52"
    "C9DE2BCBF6955817183995497CEA956AE515D2261898FA051015728E5A8AAAC42DAD331"
    "70D04507A33A85521ABDF1CBA64ECFB850458DBEF0A8AEA71575D060C7DB3970F85A6E1"
    "E4C7ABF5AE8CDB0933D71E8C94E04A25619DCEE3D2261AD2EE6BF12FFA06D98A0864D"
    "87602733EC86A64521F2B18177B200CBBE117577A615D6C770988C0BAD946E208E24FA"
    "074E5AB3143DB5BFCE0FD108E4B82D120A93AD2CAFFFFFFFFFFFFFFFF", 16,
)
WIDTH = 384
USER = b"aura"


class SecurityError(ValueError):
    """Invalid or unauthenticated Security2 exchange."""


def integer_bytes(value, width=None):
    return value.to_bytes(width or max(1, (value.bit_length() + 7) // 8), "big")


def hash_integer(data):
    return int.from_bytes(sha512(data).digest(), "big")


MULTIPLIER = hash_integer(integer_bytes(PRIME) + integer_bytes(5, WIDTH))


def _varint(value):
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def _field(number, value):
    if isinstance(value, bytes):
        return _varint(number * 8 + 2) + _varint(len(value)) + value
    return _varint(number * 8) + _varint(value)


def _fields(data, allowed):
    """Decode this bounded subset of session.proto and sec2.proto."""
    position = 0

    def varint():
        nonlocal position
        value = 0
        for shift in (0, 7, 14):
            if position == len(data):
                break
            byte = data[position]
            position += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise SecurityError

    fields = {}
    while position < len(data):
        number, kind = divmod(varint(), 8)
        if number in fields or allowed.get(number) != kind:
            raise SecurityError
        value = varint()
        if kind == 2:
            end = position + value
            if end > len(data):
                raise SecurityError
            value = data[position:end]
            position = end
        fields[number] = value
    return fields


def _packet(message, contents):
    command = 20 if message == 0 else 22
    return _field(2, 2) + _field(12, _field(1, message) + _field(command, contents))


def _response(data, message):
    session = _fields(data, {2: 0, 12: 2})
    if session.get(2) != 2:
        raise SecurityError
    response = 21 if message == 1 else 23
    payload = _fields(session.get(12, b""), {1: 0, response: 2})
    if payload.get(1) != message:
        raise SecurityError
    fields = _fields(payload.get(response, b""), {1: 0, 2: 2, 3: 2})
    if fields.get(1, 0) != 0:
        raise SecurityError
    return fields.get(2, b""), fields.get(3, b"")


class Security2:
    """One SRP-3072/SHA-512 exchange, followed by one patch-1 AES-GCM stream."""

    def __init__(self):
        for _ in range(16):
            self._private = secrets.randbits(255) | (1 << 255)
            self.public = integer_bytes(pow(5, self._private, PRIME))
            if len(self.public) == WIDTH:
                break
        else:
            raise SecurityError

    def hello(self):
        return _packet(0, _field(1, USER) + _field(2, self.public))

    def challenge(self, data, code):
        public, salt = _response(data, 1)
        server = int.from_bytes(public, "big")
        if len(salt) != 16 or not 1 <= len(public) <= WIDTH or not 0 < server < PRIME:
            raise SecurityError
        scrambling = hash_integer(self.public + public.rjust(WIDTH, b"\0"))
        if not scrambling:
            raise SecurityError
        secret = hash_integer(salt + sha512(USER + b":" + code.encode("ascii")).digest())
        verifier = pow(5, secret, PRIME)
        shared = pow(server - MULTIPLIER * verifier, self._private + scrambling * secret, PRIME)
        self._private = 0
        key = sha512(integer_bytes(shared)).digest()
        group = bytes(a ^ b for a, b in zip(
            sha512(integer_bytes(PRIME)).digest(), sha512(integer_bytes(5, WIDTH)).digest(), strict=True,
        ))
        proof = sha512(group + sha512(USER).digest() + salt + self.public + public + key).digest()
        self._expected = sha512(self.public + proof + key).digest()
        self._cipher = AESGCM(key[:32])
        return _packet(2, _field(1, proof))

    def authenticate(self, data):
        proof, nonce = _response(data, 3)
        if len(nonce) != 12 or not compare_digest(proof, self._expected):
            raise SecurityError
        self._nonce = nonce[:8]
        self._counter = int.from_bytes(nonce[8:], "big")
        self._expected = b""

    def _next_nonce(self):
        if self._counter >= 0xFFFFFFFF:
            raise SecurityError
        nonce = self._nonce + self._counter.to_bytes(4, "big")
        self._counter += 1
        return nonce

    def encrypt(self, data):
        return self._cipher.encrypt(self._next_nonce(), data, None)

    def decrypt(self, data):
        return self._cipher.decrypt(self._next_nonce(), data, None)
