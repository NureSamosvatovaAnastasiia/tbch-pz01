import shutil
import tempfile
import time
import unittest

from minichain.client import request_json
from minichain.crypto import Wallet
from minichain.node import Node
from minichain.params import Params
from minichain.transaction import Transaction

PARAMS = Params(initial_difficulty=8, adjust_interval=1000)


def wait_for(predicate, timeout=10.0, what="condition"):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(f"timeout waiting for {what}")


class ThreeNodeNetworkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.nodes = [Node("127.0.0.1", 0, f"{self.tmp}/n{i}", PARAMS, name=f"n{i}") for i in range(3)]
        for n in self.nodes:
            for m in self.nodes:
                n.add_peer(m.url)
            n.start_background()
        self.alice, self.bob = Wallet.generate(), Wallet.generate()

    def tearDown(self):
        for n in self.nodes:
            n.shutdown()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def heights(self):
        return [request_json(n.url + "/status")["height"] for n in self.nodes]

    def mine(self, i, address):
        return request_json(self.nodes[i].url + "/mine", "POST", {"address": address})

    def send(self, i, tx):
        return request_json(self.nodes[i].url + "/transactions", "POST", tx.to_dict())

    def balance(self, i, address):
        return request_json(f"{self.nodes[i].url}/account/{address}")["balance"]

    def test_gossip_partition_fork_and_reorg(self):
        n1, n2, n3 = self.nodes
        self.mine(0, self.alice.address)
        self.mine(0, self.alice.address)
        wait_for(lambda: self.heights() == [2, 2, 2], what="blocks to propagate")

        t1 = Transaction.create_signed(self.alice, self.bob.address, 10, 1, 0)
        self.send(1, t1)
        wait_for(lambda: all(request_json(n.url + "/status")["mempool"] == 1 for n in self.nodes), what="tx gossip")
        self.mine(2, self.alice.address)
        wait_for(lambda: self.heights() == [3, 3, 3], what="block 3")
        self.assertEqual([self.balance(i, self.bob.address) for i in range(3)], [10, 10, 10])
        for n in self.nodes:
            self.assertTrue(request_json(n.url + "/validate")["valid"])

        request_json(n3.url + "/network", "POST", {"online": False})
        t2 = Transaction.create_signed(self.alice, self.bob.address, 7, 1, 1)
        self.send(0, t2)                                   
        wait_for(lambda: request_json(n2.url + "/status")["mempool"] == 1, what="t2 on node 1")
        self.mine(0, self.alice.address)                   
        wait_for(lambda: self.heights()[:2] == [4, 4], what="branch A")
        self.assertEqual(self.heights()[2], 3)             
        t3 = Transaction.create_signed(self.bob, self.alice.address, 5, 1, 0)   
        self.send(2, t3)                                   
        self.mine(2, self.alice.address)                   
        self.mine(2, self.alice.address)
        self.assertEqual(self.heights(), [4, 4, 5])      
        self.assertNotEqual(request_json(n1.url + "/status")["tip"], request_json(n3.url + "/status")["tip"])

        request_json(n3.url + "/network", "POST", {"online": True})
        wait_for(lambda: self.heights() == [5, 5, 5], what="reorg to the heavier chain")
        tips = {request_json(n.url + "/status")["tip"] for n in self.nodes}
        self.assertEqual(len(tips), 1)
        wait_for(lambda: request_json(n1.url + "/status")["mempool"] >= 1, what="t2 back in the mempool")
        pool = request_json(n1.url + "/mempool")["transactions"]
        self.assertIn(t2.txid, [Transaction.from_dict(x).txid for x in pool])
        self.assertEqual(self.balance(0, self.bob.address), 10 - 5 - 1)   
        self.mine(0, self.alice.address)
        wait_for(lambda: self.heights() == [6, 6, 6] and all(self.balance(i, self.bob.address) == 4 + 7 for i in range(3)),
                 what="t2 confirmed everywhere")


if __name__ == "__main__":
    unittest.main()
