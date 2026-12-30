from dataclasses import dataclass
from typing import List, Optional

from .block import BlockHeader, block_work, meets_difficulty
from .chain import Blockchain, ValidationError, expected_difficulty, make_genesis
from .client import request_json
from .merkle import verify_merkle_proof
from .params import Params
from .transaction import Transaction



class LocalSource:
    def __init__(self, chain: Blockchain):
        self.chain = chain

    def get_headers(self) -> List[dict]:
        return [dict(b.header.to_dict(), hash=b.hash) for b in self.chain.blocks]

    def get_proof(self, txid: str) -> Optional[dict]:
        return self.chain.proof_for(txid)


class HttpSource:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def get_headers(self) -> List[dict]:
        return request_json(self.url + "/headers")["headers"]

    def get_proof(self, txid: str) -> Optional[dict]:
        try:
            return request_json(f"{self.url}/proof/{txid}")
        except Exception:
            return None


@dataclass
class ProofResult:
    ok: bool
    reason: str
    block_index: Optional[int] = None
    confirmations: int = 0


class LightClient:
    def __init__(self, params: Params, source):
        self.params = params
        self.source = source
        self.headers: List[BlockHeader] = [make_genesis(params).header]

    @property
    def work(self) -> int:
        return sum(block_work(h.difficulty) for h in self.headers)

    def sync(self) -> int:
        try:
            candidate = [BlockHeader.from_dict(h) for h in self.source.get_headers()]
        except ValueError as e:
            raise ValidationError(f"bad headers from node: {e}") from None
        self._verify_header_chain(candidate)
        if sum(block_work(h.difficulty) for h in candidate) > self.work:
            self.headers = candidate
        return len(self.headers)

    def _verify_header_chain(self, headers: List[BlockHeader]) -> None:
        if not headers or headers[0] != make_genesis(self.params).header:
            raise ValidationError("header 0 is not the expected genesis")
        for i in range(1, len(headers)):
            h, prev = headers[i], headers[i - 1]
            if h.index != i:
                raise ValidationError(f"header {i}: wrong index")
            if h.prev_hash != prev.hash():
                raise ValidationError(f"header {i}: prev_hash does not match header {i - 1}")
            if h.timestamp < prev.timestamp:
                raise ValidationError(f"header {i}: timestamp goes backwards")
            if h.difficulty != expected_difficulty(headers[:i], self.params):
                raise ValidationError(f"header {i}: wrong difficulty")
            if not meets_difficulty(h.hash(), h.difficulty):
                raise ValidationError(f"header {i}: proof of work is invalid")

    def verify_transaction(self, txid: str) -> ProofResult:
        data = self.source.get_proof(txid)
        if not data:
            return ProofResult(False, "node has no proof for this transaction")
        try:
            idx = data["block_index"]
            tx = Transaction.from_dict(data["tx"])
            proof = data["proof"]
        except (KeyError, ValueError, TypeError) as e:
            return ProofResult(False, f"malformed proof: {e}")
        if not isinstance(idx, int) or not 0 < idx < len(self.headers):
            return ProofResult(False, "block index is unknown to this client")
        if tx.txid != txid:
            return ProofResult(False, "node returned a different transaction")
        err = None if tx.is_coinbase else (tx.check_format() or tx.check_signature())
        if err:
            return ProofResult(False, f"transaction is invalid: {err}")
        if not verify_merkle_proof(txid, proof, self.headers[idx].merkle_root):
            return ProofResult(False, "merkle proof does not match the merkle root in the block header", idx)
        return ProofResult(True, "transaction is included in the block", idx, len(self.headers) - idx)
