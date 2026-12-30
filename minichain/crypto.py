import hashlib
import json
import os

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ADDRESS_LEN = 40  
_HEX = set("0123456789abcdef")


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def is_hex(s, length=None) -> bool:
    if not isinstance(s, str):
        return False
    if length is not None and len(s) != length:
        return False
    return len(s) > 0 and all(c in _HEX for c in s)


def is_address(s) -> bool:
    return is_hex(s, ADDRESS_LEN)


def address_from_public_key(public_key_hex: str) -> str:
    return sha256_hex(bytes.fromhex(public_key_hex))[:ADDRESS_LEN]


class Wallet:

    def __init__(self, private_key: Ed25519PrivateKey):
        self._private_key = private_key

    @classmethod
    def generate(cls) -> "Wallet":
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_private_hex(cls, private_hex: str) -> "Wallet":
        return cls(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_hex)))

    @property
    def private_hex(self) -> str:
        raw = self._private_key.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        return raw.hex()

    @property
    def public_hex(self) -> str:
        raw = self._private_key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        return raw.hex()

    @property
    def address(self) -> str:
        return address_from_public_key(self.public_hex)

    def sign(self, message: bytes) -> str:
        return self._private_key.sign(message).hex()

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        data = {"private_key": self.private_hex, "public_key": self.public_hex, "address": self.address}
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)

    @classmethod
    def load(cls, path: str) -> "Wallet":
        with open(path) as f:
            return cls.from_private_hex(json.load(f)["private_key"])


def verify_signature(public_key_hex: str, message: bytes, signature_hex: str) -> bool:
    """True, лише якщо підпис коректний. Будь-яка помилка формату = False."""
    try:
        if not (is_hex(public_key_hex, 64) and is_hex(signature_hex, 128)):
            return False
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex)).verify(
            bytes.fromhex(signature_hex), message
        )
        return True
    except (InvalidSignature, ValueError):
        return False
