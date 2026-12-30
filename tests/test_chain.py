import copy
import os
import tempfile
import unittest

from minichain.chain import Blockchain, total_work
from minichain.crypto import Wallet
from minichain.light_client import LightClient, LocalSource
from minichain.mempool import Mempool
from minichain.merkle import merkle_root
from minichain.miner import build_block, mine_block, mine_next
from minichain.params import Params
from minichain.transaction import Transaction

FAST = Params(initial_difficulty=8, adjust_interval=1000)  


def funded_chain(params=FAST, blocks=2):
    """Ланцюг, у якому Alice намайнила `blocks` блоків і має гроші."""
    chain, pool = Blockchain(params), Mempool()
    alice, bob, carol = Wallet.generate(), Wallet.generate(), Wallet.generate()
    for _ in range(blocks):
        mine_next(chain, alice.address, pool)
    return chain, pool, alice, bob, carol


def tx(wallet, to, amount, fee=1, nonce=0):
    return Transaction.create_signed(wallet, to, amount, fee, nonce)


class ChainTests(unittest.TestCase):
    def test_reward_includes_fees_and_balances_are_exact(self):
        chain, pool, alice, bob, carol = funded_chain(blocks=2)           
        self.assertTrue(pool.add(tx(alice, bob.address, 30, fee=5), chain)[0])
        mine_next(chain, carol.address, pool)
        self.assertEqual(chain.balance(bob.address), 30)
        self.assertEqual(chain.balance(alice.address), 100 - 35)
        self.assertEqual(chain.balance(carol.address), FAST.block_reward + 5)      
        self.assertEqual(sum(chain.state.balances.values()), 3 * FAST.block_reward)  

    def test_attack_changing_amount_in_old_block_is_detected(self):
        chain, pool, alice, bob, carol = funded_chain()
        pool.add(tx(alice, bob.address, 30), chain)
        mine_next(chain, carol.address, pool)
        mine_next(chain, carol.address, pool)
        chain.blocks[3].transactions[1].amount = 99
        ok, msg = chain.validate()
        self.assertFalse(ok)
        self.assertIn("block 3", msg)

    def test_attack_rewriting_block_and_its_hash_breaks_next_link(self):
        chain, pool, alice, bob, carol = funded_chain(blocks=3)
        victim = chain.blocks[2]
        victim.transactions[0] = Transaction.coinbase(bob.address, FAST.block_reward, victim.index)
        victim.header.merkle_root = merkle_root([t.txid for t in victim.transactions])
        mine_block(victim)
        ok, msg = chain.validate()
        self.assertFalse(ok)
        self.assertIn("block 3", msg)
        self.assertIn("chain link is broken", msg)

    def test_chain_survives_save_and_load(self):
        chain, pool, alice, bob, _ = funded_chain()
        pool.add(tx(alice, bob.address, 10), chain)
        mine_next(chain, alice.address, pool)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "chain.json")
            chain.save(path)
            loaded = Blockchain.load(path, FAST)
        self.assertEqual(loaded.tip.hash, chain.tip.hash)
        self.assertEqual(loaded.balance(bob.address), 10)


class DifficultyTests(unittest.TestCase):
    P = Params(initial_difficulty=10, adjust_interval=4, target_block_time=10)

    def chain_with_spacing(self, seconds, n=4):
        chain, alice = Blockchain(self.P), Wallet.generate()
        ts = self.P.genesis_timestamp
        for _ in range(n):
            ts += seconds
            mine_next(chain, alice.address, timestamp=ts)
        return chain

    def test_difficulty_rises_when_blocks_are_too_fast(self):
        self.assertEqual(self.chain_with_spacing(1).next_difficulty(), 12)    

    def test_difficulty_falls_when_blocks_are_too_slow(self):
        self.assertEqual(self.chain_with_spacing(40).next_difficulty(), 8)


class ForkChoiceTests(unittest.TestCase):
    def test_heavier_chain_wins_even_if_shorter(self):
        P = Params(initial_difficulty=6, adjust_interval=3, target_block_time=10)
        alice = Wallet.generate()

        def build(spacing, n):
            c, ts = Blockchain(P), P.genesis_timestamp
            for _ in range(n):
                ts += spacing
                mine_next(c, alice.address, timestamp=ts)
            return c

        slow, fast = build(100, 9), build(1, 6)     
        self.assertGreater(slow.height, fast.height)
        self.assertGreater(total_work(fast.blocks), total_work(slow.blocks))
        self.assertTrue(slow.try_replace(fast.blocks).replaced)
        self.assertFalse(fast.try_replace(build(100, 9).blocks).replaced)

    def test_orphaned_transactions_return_to_mempool_after_reorg(self):
        chain_a, pool_a, alice, bob, carol = funded_chain(blocks=2)
        chain_b = copy.deepcopy(chain_a)
        t = tx(alice, bob.address, 10)
        pool_a.add(t, chain_a)
        mine_next(chain_a, carol.address, pool_a)           
        mine_next(chain_b, carol.address)                  
        mine_next(chain_b, carol.address)
        res = chain_a.try_replace(chain_b.blocks)
        self.assertTrue(res.replaced)
        self.assertEqual([x.txid for x in res.orphaned], [t.txid])
        self.assertEqual(pool_a.rebuild(chain_a, res.orphaned), 1)
        self.assertIn(t.txid, pool_a)


class MempoolTests(unittest.TestCase):
    def setUp(self):
        self.chain, self.pool, self.alice, self.bob, self.carol = funded_chain(blocks=2)   # у Alice 100

    def test_forged_signature_is_rejected(self):
        t = tx(self.alice, self.bob.address, 10)
        t.signature = "ab" * 64
        ok, why = self.pool.add(t, self.chain)
        self.assertFalse(ok)
        self.assertIn("invalid signature", why)

    def test_double_spend_second_transaction_is_rejected(self):
        self.assertTrue(self.pool.add(tx(self.alice, self.bob.address, 99, fee=1, nonce=0), self.chain)[0])
        ok, why = self.pool.add(tx(self.alice, self.carol.address, 99, fee=1, nonce=1), self.chain)
        self.assertFalse(ok)
        self.assertRegex(why, "insufficient funds|not enough funds")   
        ok, why = self.pool.add(tx(self.alice, self.carol.address, 99, fee=1, nonce=0), self.chain)
        self.assertFalse(ok)
        self.assertIn("bad nonce", why)                              

    def test_replay_of_confirmed_transaction_is_rejected(self):
        t = tx(self.alice, self.bob.address, 10)
        self.pool.add(t, self.chain)
        mine_next(self.chain, self.carol.address, self.pool)
        ok, why = self.pool.add(t, self.chain)
        self.assertFalse(ok)
        self.assertIn("already confirmed", why)


class BlockSizeTests(unittest.TestCase):
    def test_block_size_limit_and_fee_rate_selection(self):
        tx_size = tx(Wallet.generate(), "1" * 40, 1).size
        P = Params(initial_difficulty=8, adjust_interval=1000, max_block_bytes=2 * tx_size + 300 + 20)
        chain, pool = Blockchain(P), Mempool()
        wallets = [Wallet.generate() for _ in range(4)]
        for w in wallets:
            mine_next(chain, w.address, pool)            
        sink = Wallet.generate().address
        for w, fee in zip(wallets, [1, 9, 5, 7]):
            self.assertTrue(pool.add(tx(w, sink, 10, fee=fee), chain)[0])
        chosen = pool.select_for_block(chain)
        self.assertEqual(sorted(t.fee for t in chosen), [7, 9])        
        block = mine_next(chain, wallets[0].address, pool)
        self.assertLessEqual(block.size_bytes, P.max_block_bytes)
        self.assertEqual(len(pool), 2)                                  


class LightClientTests(unittest.TestCase):
    def setUp(self):
        self.chain, self.pool, self.alice, self.bob, _ = funded_chain(blocks=2)
        self.t = tx(self.alice, self.bob.address, 10)
        self.pool.add(self.t, self.chain)
        mine_next(self.chain, self.alice.address, self.pool)
        mine_next(self.chain, self.alice.address, self.pool)

    def test_client_verifies_transaction_using_headers_only(self):
        client = LightClient(FAST, LocalSource(self.chain))
        client.sync()
        r = client.verify_transaction(self.t.txid)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual((r.block_index, r.confirmations), (3, 2))

    def test_lying_node_with_tampered_proof_is_caught(self):
        source = LocalSource(self.chain)
        fake = copy.deepcopy(source.get_proof(self.t.txid))
        fake["proof"][0]["hash"] = "00" * 32
        source.get_proof = lambda txid: fake
        client = LightClient(FAST, source)
        client.sync()
        r = client.verify_transaction(self.t.txid)
        self.assertFalse(r.ok)
        self.assertIn("merkle", r.reason)


if __name__ == "__main__":
    unittest.main()
