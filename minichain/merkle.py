from typing import List

from .crypto import sha256, sha256_hex

_LEAF = b"\x00"
_NODE = b"\x01"


def _leaf(txid_hex: str) -> bytes:
    return sha256(_LEAF + bytes.fromhex(txid_hex))


def _node(left: bytes, right: bytes) -> bytes:
    return sha256(_NODE + left + right)


def _build_levels(txids: List[str]) -> List[List[bytes]]:
    level = [_leaf(t) for t in txids]
    levels = []
    while True:
        if len(level) > 1 and len(level) % 2 == 1:
            level = level + [level[-1]]
        levels.append(level)
        if len(level) == 1:
            return levels
        level = [_node(level[i], level[i + 1]) for i in range(0, len(level), 2)]


def merkle_root(txids: List[str]) -> str:
    if not txids:
        return sha256_hex(b"")
    return _build_levels(txids)[-1][0].hex()


def merkle_proof(txids: List[str], index: int) -> List[dict]:
    if not 0 <= index < len(txids):
        raise IndexError("transaction index out of range")
    proof = []
    for level in _build_levels(txids)[:-1]:
        sibling = index ^ 1
        proof.append({"hash": level[sibling].hex(), "side": "right" if index % 2 == 0 else "left"})
        index //= 2
    return proof


def verify_merkle_proof(txid: str, proof: List[dict], root: str) -> bool:
    try:
        cur = _leaf(txid)
        for step in proof:
            sibling = bytes.fromhex(step["hash"])
            if step["side"] == "right":
                cur = _node(cur, sibling)
            elif step["side"] == "left":
                cur = _node(sibling, cur)
            else:
                return False
        return cur.hex() == root
    except (ValueError, KeyError, TypeError):
        return False
