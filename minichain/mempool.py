from collections import defaultdict
from typing import Dict, Iterable, List, Tuple

from .chain import Blockchain
from .transaction import COINBASE_SENDER, Transaction


def coinbase_reserve(chain: Blockchain) -> int:
    return Transaction.coinbase(COINBASE_SENDER, 10 ** 15, chain.height + 1).size


class Mempool:
    def __init__(self):
        self.txs: Dict[str, Transaction] = {} 

    def __len__(self) -> int:
        return len(self.txs)

    def __contains__(self, txid: str) -> bool:
        return txid in self.txs

    def pending_of(self, sender: str) -> List[Transaction]:
        return sorted((t for t in self.txs.values() if t.sender == sender), key=lambda t: t.nonce)

    def pending_cost(self, sender: str) -> int:
        return sum(t.amount + t.fee for t in self.pending_of(sender))

    def add(self, tx: Transaction, chain: Blockchain) -> Tuple[bool, str]:
        if tx.is_coinbase:
            return False, "coinbase transactions cannot be submitted"
        err = tx.check_format() or tx.check_signature()
        if err:
            return False, f"rejected: {err}"
        txid = tx.txid
        if txid in self.txs:
            return False, "rejected: duplicate, this transaction is already in the mempool"
        confirmed_in = chain.state.txids.get(txid)
        if confirmed_in is not None:
            return False, f"rejected: duplicate, this transaction is already confirmed in block {confirmed_in}"
        if tx.size > chain.params.max_block_bytes - coinbase_reserve(chain):
            return False, "rejected: transaction is too large to ever fit in a block"
        pending = self.pending_of(tx.sender)
        confirmed_nonce = chain.state.nonce(tx.sender)
        expected = confirmed_nonce + len(pending)
        if tx.nonce != expected:
            note = " (this nonce is already used: replay or double spend)" if tx.nonce < expected else " (gap in nonce sequence)"
            return False, f"rejected: bad nonce {tx.nonce}, expected {expected}{note}"
        available = chain.state.balance(tx.sender) - self.pending_cost(tx.sender)
        if tx.amount + tx.fee > available:
            return False, (f"rejected: insufficient funds, available {available} "
                           f"(balance {chain.state.balance(tx.sender)} minus pending {self.pending_cost(tx.sender)}), "
                           f"needs {tx.amount + tx.fee}")
        self.txs[txid] = tx
        return True, "accepted"

    def remove(self, txids: Iterable[str]) -> None:
        for t in txids:
            self.txs.pop(t, None)

    def rebuild(self, chain: Blockchain, extra: Iterable[Transaction] = ()) -> int:
        extra = list(extra)
        candidates = list(self.txs.values()) + extra
        order = {t.txid: i for i, t in enumerate(candidates)}
        candidates.sort(key=lambda t: (t.nonce, order[t.txid])) 
        self.txs = {}
        for tx in candidates:
            self.add(tx, chain)
        return sum(1 for t in extra if t.txid in self.txs)

    def select_for_block(self, chain: Blockchain) -> List[Transaction]:
        budget = chain.params.max_block_bytes - coinbase_reserve(chain)
        queues = defaultdict(list)
        for tx in self.txs.values():
            queues[tx.sender].append(tx)
        for q in queues.values():
            q.sort(key=lambda t: t.nonce)
        arrival = {txid: i for i, txid in enumerate(self.txs)}
        balances = {s: chain.state.balance(s) for s in queues}
        nonces = {s: chain.state.nonce(s) for s in queues}

        selected: List[Transaction] = []
        used = 0
        while True:
            best = None
            for sender, q in queues.items():
                if not q:
                    continue
                tx = q[0]
                if tx.nonce != nonces[sender] or tx.size > budget - used or tx.amount + tx.fee > balances[sender]:
                    continue
                if best is None:
                    best = tx
                    continue
                lhs, rhs = tx.fee * best.size, best.fee * tx.size  
                if lhs > rhs or (lhs == rhs and arrival[tx.txid] < arrival[best.txid]):
                    best = tx
            if best is None:
                return selected
            selected.append(best)
            queues[best.sender].pop(0)
            balances[best.sender] -= best.amount + best.fee
            nonces[best.sender] += 1
            used += best.size
