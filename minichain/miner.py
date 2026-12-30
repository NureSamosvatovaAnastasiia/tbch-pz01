import hashlib
import time
from typing import Callable, Iterable, Optional

from .block import Block, BlockHeader
from .chain import Blockchain
from .mempool import Mempool
from .merkle import merkle_root
from .transaction import Transaction


def build_block(chain: Blockchain, miner_address: str, txs: Iterable[Transaction],
                timestamp: Optional[int] = None) -> Block:
    txs = list(txs)
    index = chain.height + 1
    prev = chain.tip
    if timestamp is None:
        timestamp = max(int(time.time()), prev.header.timestamp)
    fees = sum(tx.fee for tx in txs)
    coinbase = Transaction.coinbase(miner_address, chain.params.block_reward + fees, index)
    all_txs = [coinbase] + txs
    header = BlockHeader(
        index=index,
        timestamp=timestamp,
        prev_hash=prev.hash,
        merkle_root=merkle_root([t.txid for t in all_txs]),
        difficulty=chain.next_difficulty(),
        nonce=0,
    )
    return Block(header, all_txs)


def find_nonce(header: BlockHeader, stop: Optional[Callable[[], bool]] = None) -> Optional[int]:
    target = 1 << (256 - header.difficulty)
    base = hashlib.sha256(header.prefix_bytes())
    nonce = 0
    while True:
        h = base.copy()
        h.update(str(nonce).encode("ascii"))
        if int.from_bytes(h.digest(), "big") < target:
            return nonce
        nonce += 1
        if stop is not None and nonce & 0x3FFF == 0 and stop():
            return None


def mine_block(block: Block, stop: Optional[Callable[[], bool]] = None) -> Optional[Block]:
    nonce = find_nonce(block.header, stop)
    if nonce is None:
        return None
    block.header.nonce = nonce
    return block


def mine_next(chain: Blockchain, miner_address: str, mempool: Optional[Mempool] = None,
              txs: Optional[Iterable[Transaction]] = None, timestamp: Optional[int] = None) -> Block:
    """Зручна обгортка для скриптів і тестів: відібрати транзакції, намайнити і додати в ланцюг."""
    if txs is None:
        txs = mempool.select_for_block(chain) if mempool is not None else []
    block = mine_block(build_block(chain, miner_address, txs, timestamp))
    chain.add_block(block)
    if mempool is not None:
        mempool.remove(t.txid for t in block.transactions)
        mempool.rebuild(chain)
    return block
