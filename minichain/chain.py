import json
import math
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .block import Block, BlockHeader, block_work, meets_difficulty
from .merkle import merkle_proof, merkle_root
from .params import Params
from .transaction import Transaction


class ValidationError(Exception):
    """Блок або ланцюг порушує правила консенсусу."""



def make_genesis(params: Params) -> Block:
    header = BlockHeader(
        index=0,
        timestamp=params.genesis_timestamp,
        prev_hash="0" * 64,
        merkle_root=merkle_root([]),
        difficulty=params.initial_difficulty,
        nonce=0,
    )
    return Block(header, [])



def expected_difficulty(headers: List[BlockHeader], params: Params) -> int:
    i = len(headers)
    prev = headers[-1]
    if i % params.adjust_interval != 0:
        return prev.difficulty
    first = max(i - params.adjust_interval, 1)
    last = i - 1
    intervals = last - first
    if intervals <= 0:
        return prev.difficulty
    actual = max(headers[last].timestamp - headers[first].timestamp, 1)
    expected = intervals * params.target_block_time
    delta = math.floor(math.log2(expected / actual) + 0.5)
    delta = max(-params.max_adjust_bits, min(params.max_adjust_bits, delta))
    return max(params.min_difficulty, prev.difficulty + delta)


def total_work(blocks) -> int:
    return sum(block_work(b.header.difficulty) for b in blocks)



@dataclass
class ChainState:
    balances: Dict[str, int] = field(default_factory=dict)
    nonces: Dict[str, int] = field(default_factory=dict)   
    txids: Dict[str, int] = field(default_factory=dict)    

    def copy(self) -> "ChainState":
        return ChainState(dict(self.balances), dict(self.nonces), dict(self.txids))

    def balance(self, address: str) -> int:
        return self.balances.get(address, 0)

    def nonce(self, address: str) -> int:
        return self.nonces.get(address, 0)




def check_block_header(block: Block, prev: Block, headers: List[BlockHeader],
                       params: Params, now: Optional[float] = None) -> None:
    h = block.header
    if h.index != prev.header.index + 1:
        raise ValidationError(f"wrong index {h.index}, expected {prev.header.index + 1}")
    if h.prev_hash != prev.hash:
        raise ValidationError(f"prev_hash {h.prev_hash[:12]}... does not match hash of block {prev.header.index} "
                              f"({prev.hash[:12]}...): chain link is broken")
    if h.timestamp < prev.header.timestamp:
        raise ValidationError("timestamp is earlier than the previous block")
    if now is not None and h.timestamp > now + params.max_future_drift:
        raise ValidationError("timestamp is too far in the future")
    expected = expected_difficulty(headers, params)
    if h.difficulty != expected:
        raise ValidationError(f"wrong difficulty {h.difficulty}, expected {expected}")
    if not meets_difficulty(block.hash, h.difficulty):
        raise ValidationError("hash does not satisfy the difficulty (proof of work is invalid)")
    if block.compute_merkle() != h.merkle_root:
        raise ValidationError("merkle root does not match the block transactions")


def apply_block(state: ChainState, block: Block, params: Params) -> None:
    txs = block.transactions
    if not txs:
        raise ValidationError("block has no transactions (coinbase is missing)")
    if block.size_bytes > params.max_block_bytes:
        raise ValidationError(f"block is too large: {block.size_bytes} > {params.max_block_bytes} bytes")
    coinbase = txs[0]
    if not coinbase.is_coinbase:
        raise ValidationError("the first transaction must be the coinbase (miner reward)")
    err = coinbase.check_format()
    if err:
        raise ValidationError(f"coinbase: {err}")
    if coinbase.nonce != block.index:
        raise ValidationError("coinbase nonce must equal the block index")

    fees = 0
    seen = set()
    for n, tx in enumerate(txs[1:], start=1):
        where = f"tx #{n} ({tx.txid[:10]}...)"
        if tx.is_coinbase:
            raise ValidationError(f"{where}: more than one coinbase transaction")
        err = tx.check_format() or tx.check_signature()
        if err:
            raise ValidationError(f"{where}: {err}")
        if tx.txid in state.txids or tx.txid in seen:
            raise ValidationError(f"{where}: duplicate transaction")
        expected_nonce = state.nonce(tx.sender)
        if tx.nonce != expected_nonce:
            raise ValidationError(f"{where}: bad nonce {tx.nonce}, expected {expected_nonce}")
        cost = tx.amount + tx.fee
        if state.balance(tx.sender) < cost:
            raise ValidationError(f"{where}: insufficient funds (balance {state.balance(tx.sender)}, needs {cost})")
        state.balances[tx.sender] = state.balance(tx.sender) - cost
        state.nonces[tx.sender] = expected_nonce + 1
        state.balances[tx.recipient] = state.balance(tx.recipient) + tx.amount
        fees += tx.fee
        seen.add(tx.txid)
        state.txids[tx.txid] = block.index

    expected_reward = params.block_reward + fees
    if coinbase.amount != expected_reward:
        raise ValidationError(f"coinbase amount {coinbase.amount}, expected {expected_reward} "
                              f"(reward {params.block_reward} + fees {fees})")
    state.balances[coinbase.recipient] = state.balance(coinbase.recipient) + coinbase.amount
    state.txids[coinbase.txid] = block.index


def validate_blocks(blocks: List[Block], params: Params, now: Optional[float] = None) -> ChainState:
    if not blocks:
        raise ValidationError("chain is empty")
    genesis = make_genesis(params)
    if blocks[0].header != genesis.header or blocks[0].transactions:
        raise ValidationError("block 0: genesis block differs from the expected one")
    state = ChainState()
    headers = [blocks[0].header]
    for i in range(1, len(blocks)):
        block = blocks[i]
        try:
            check_block_header(block, blocks[i - 1], headers, params, now)
            apply_block(state, block, params)
        except ValidationError as e:
            raise ValidationError(f"block {i}: {e}") from None
        headers.append(block.header)
    return state



@dataclass
class ReplaceResult:
    replaced: bool
    reason: str
    orphaned: List[Transaction] = field(default_factory=list)  
    fork_point: Optional[int] = None                          


class Blockchain:
    def __init__(self, params: Optional[Params] = None):
        self.params = params or Params()
        self.blocks: List[Block] = [make_genesis(self.params)]
        self.state = ChainState()

    @property
    def tip(self) -> Block:
        return self.blocks[-1]

    @property
    def height(self) -> int:
        return len(self.blocks) - 1

    @property
    def total_work(self) -> int:
        return total_work(self.blocks)

    def headers(self) -> List[BlockHeader]:
        return [b.header for b in self.blocks]

    def next_difficulty(self) -> int:
        return expected_difficulty(self.headers(), self.params)

    def balance(self, address: str) -> int:
        return self.state.balance(address)

    def nonce(self, address: str) -> int:
        return self.state.nonce(address)

    def find_tx(self, txid: str) -> Optional[Tuple[int, Transaction]]:
        idx = self.state.txids.get(txid)
        if idx is None:
            return None
        for tx in self.blocks[idx].transactions:
            if tx.txid == txid:
                return idx, tx
        return None

    def proof_for(self, txid: str) -> Optional[dict]:
        found = self.find_tx(txid)
        if not found:
            return None
        idx, tx = found
        block = self.blocks[idx]
        txids = [t.txid for t in block.transactions]
        return {
            "block_index": idx,
            "block_hash": block.hash,
            "merkle_root": block.header.merkle_root,
            "tx": tx.to_dict(),
            "proof": merkle_proof(txids, txids.index(txid)),
        }

    def add_block(self, block: Block, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        new_state = self.state.copy()
        try:
            check_block_header(block, self.tip, self.headers(), self.params, now)
            apply_block(new_state, block, self.params)
        except ValidationError as e:
            raise ValidationError(f"block {block.index}: {e}") from None
        self.blocks.append(block)
        self.state = new_state

    def validate(self) -> Tuple[bool, str]:
        try:
            validate_blocks(self.blocks, self.params)
        except ValidationError as e:
            return False, str(e)
        return True, f"ok: {len(self.blocks)} blocks, all rules satisfied"

    def try_replace(self, new_blocks: List[Block], now: Optional[float] = None) -> ReplaceResult:
        now = time.time() if now is None else now
        try:
            new_state = validate_blocks(new_blocks, self.params, now)
        except ValidationError as e:
            return ReplaceResult(False, f"candidate chain is invalid: {e}")
        mine, theirs = self.total_work, total_work(new_blocks)
        if theirs <= mine:
            return ReplaceResult(False, f"candidate chain has no more work ({theirs} <= {mine})")
        fork_point = 0
        for a, b in zip(self.blocks, new_blocks):
            if a.hash != b.hash:
                break
            fork_point = a.index
        orphaned = [tx for blk in self.blocks[fork_point + 1:] for tx in blk.transactions[1:]
                    if tx.txid not in new_state.txids]
        self.blocks = list(new_blocks)
        self.state = new_state
        return ReplaceResult(True, f"switched to a heavier chain (work {theirs} > {mine}), fork after block {fork_point}",
                             orphaned, fork_point)

    
    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"version": 1, "blocks": [b.to_dict() for b in self.blocks]}, f)
        os.replace(tmp, path) 

    @classmethod
    def load(cls, path: str, params: Optional[Params] = None) -> "Blockchain":
        chain = cls(params)
        try:
            with open(path) as f:
                blocks = [Block.from_dict(b) for b in json.load(f)["blocks"]]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ValidationError(f"cannot read chain file: {e}") from None
        chain.state = validate_blocks(blocks, chain.params)
        chain.blocks = blocks
        return chain
