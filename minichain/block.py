from dataclasses import dataclass, field
from typing import List

from .crypto import is_hex, sha256_hex
from .merkle import merkle_root
from .transaction import Transaction


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def meets_difficulty(hash_hex: str, difficulty: int) -> bool:
    return int(hash_hex, 16) < (1 << (256 - difficulty))


def block_work(difficulty: int) -> int:
    return 1 << difficulty


@dataclass
class BlockHeader:
    index: int
    timestamp: int
    prev_hash: str
    merkle_root: str
    difficulty: int
    nonce: int = 0

    def prefix_bytes(self) -> bytes:
        return f"{self.index}|{self.timestamp}|{self.prev_hash}|{self.merkle_root}|{self.difficulty}|".encode("ascii")

    def serialize(self) -> bytes:
        return self.prefix_bytes() + str(self.nonce).encode("ascii")

    def hash(self) -> str:
        return sha256_hex(self.serialize())

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "prev_hash": self.prev_hash,
            "merkle_root": self.merkle_root,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
        }

    @classmethod
    def from_dict(cls, d) -> "BlockHeader":
        keys = ("index", "timestamp", "prev_hash", "merkle_root", "difficulty", "nonce")
        if not isinstance(d, dict) or not set(keys) <= set(d.keys()):
            raise ValueError("bad block header")
        for k in ("index", "timestamp", "difficulty", "nonce"):
            if not _is_int(d[k]):
                raise ValueError(f"header field {k} must be an integer")
        for k in ("prev_hash", "merkle_root"):
            if not is_hex(d[k], 64):
                raise ValueError(f"header field {k} must be 64 hex chars")
        return cls(*(d[k] for k in keys))


@dataclass
class Block:
    header: BlockHeader
    transactions: List[Transaction] = field(default_factory=list)

    @property
    def hash(self) -> str:
        return self.header.hash()

    @property
    def index(self) -> int:
        return self.header.index

    @property
    def timestamp(self) -> int:
        return self.header.timestamp

    @property
    def size_bytes(self) -> int:
        return sum(tx.size for tx in self.transactions)

    def compute_merkle(self) -> str:
        return merkle_root([tx.txid for tx in self.transactions])

    def to_dict(self) -> dict:
        return {
            "hash": self.hash, 
            "header": self.header.to_dict(),
            "transactions": [tx.to_dict() for tx in self.transactions],
        }

    @classmethod
    def from_dict(cls, d) -> "Block":
        if not isinstance(d, dict) or "header" not in d or not isinstance(d.get("transactions"), list):
            raise ValueError("bad block")
        return cls(BlockHeader.from_dict(d["header"]), [Transaction.from_dict(t) for t in d["transactions"]])
