import os
import tempfile
import unittest

from minichain.crypto import Wallet, sha256
from minichain.merkle import _leaf, _node, merkle_proof, merkle_root, verify_merkle_proof
from minichain.transaction import Transaction


def fake_txids(n):
    return [sha256(f"tx{i}".encode()).hex() for i in range(n)]


class WalletAndTransactionTests(unittest.TestCase):
    def setUp(self):
        self.alice, self.bob = Wallet.generate(), Wallet.generate()

    def test_signed_transaction_verifies(self):
        tx = Transaction.create_signed(self.alice, self.bob.address, 10, 1, 0)
        self.assertIsNone(tx.check_format())
        self.assertIsNone(tx.check_signature())

    def test_changing_signed_field_breaks_signature(self):
        for field, value in (("amount", 11), ("fee", 2), ("nonce", 1), ("recipient", self.alice.address)):
            tx = Transaction.create_signed(self.alice, self.bob.address, 10, 1, 0)
            setattr(tx, field, value)
            self.assertEqual(tx.check_signature(), "invalid signature", field)

    def test_wallet_save_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "w.json")
            self.alice.save(path)
            self.assertEqual(Wallet.load(path).address, self.alice.address)


class MerkleTests(unittest.TestCase):
    def test_even_number_of_transactions(self):
        t = fake_txids(4)
        l = [_leaf(x) for x in t]
        expected = _node(_node(l[0], l[1]), _node(l[2], l[3])).hex()
        self.assertEqual(merkle_root(t), expected)

    def test_odd_number_duplicates_last_hash(self):
        t = fake_txids(3)
        l = [_leaf(x) for x in t]
        expected = _node(_node(l[0], l[1]), _node(l[2], l[2])).hex()  
        self.assertEqual(merkle_root(t), expected)

    def test_empty_list_has_defined_root(self):
        self.assertEqual(merkle_root([]), sha256(b"").hex())

    def test_proofs_verify_for_every_leaf(self):
        for n in range(1, 10):
            t = fake_txids(n)
            root = merkle_root(t)
            for i in range(n):
                self.assertTrue(verify_merkle_proof(t[i], merkle_proof(t, i), root), f"n={n} i={i}")


if __name__ == "__main__":
    unittest.main()
