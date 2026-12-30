import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cluster import start_cluster, stop_cluster
from minichain.client import request_json
from minichain.crypto import Wallet
from minichain.transaction import Transaction


def status(url):
    return request_json(url + "/status")


def table(urls, title):
    print(f"\n--- {title}")
    print(f"{'вузол':<8}{'онлайн':<8}{'висота':<8}{'вершина (хеш)':<18}{'мемпул':<8}")
    for i, u in enumerate(urls, 1):
        s = status(u)
        print(f"{'node' + str(i):<8}{str(s['online']):<8}{s['height']:<8}{s['tip'][:14] + '...':<18}{s['mempool']:<8}")


def wait_until(cond, what, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(0.1)
    raise SystemExit(f"timeout: {what}")


def mine(url, address):
    return request_json(url + "/mine", "POST", {"address": address}, timeout=600)


def send(url, tx):
    return request_json(url + "/transactions", "POST", tx.to_dict())


def heights(urls):
    return [status(u)["height"] for u in urls]


def main():
    tmp = tempfile.mkdtemp()
    procs, urls = start_cluster(3, 5101, tmp, difficulty=10, adjust_interval=1000, quiet=True)
    n1, n2, n3 = urls
    alice, bob = Wallet.generate(), Wallet.generate()
    try:
        print("Три вузли запущено:", ", ".join(urls))
        for _ in range(2):
            mine(n1, alice.address)
        wait_until(lambda: heights(urls) == [2, 2, 2], "блоки не поширились")
        t1 = Transaction.create_signed(alice, bob.address, 10, 1, 0)
        send(n2, t1)
        wait_until(lambda: all(status(u)["mempool"] == 1 for u in urls), "транзакція не поширилась")
        mine(n3, alice.address)
        wait_until(lambda: heights(urls) == [3, 3, 3], "блок 3 не поширився")
        table(urls, "1. Нормальна робота: усі вузли мають однаковий ланцюг (висота 3)")

        print("\n>>> Вузол 3 відключається від мережі (розрив зв'язку)")
        request_json(n3 + "/network", "POST", {"online": False})
        t2 = Transaction.create_signed(alice, bob.address, 7, 1, 1)
        send(n1, t2)                                  
        wait_until(lambda: status(n2)["mempool"] == 1, "t2 не дійшла до вузла 2")
        mine(n1, alice.address)                        
        wait_until(lambda: heights(urls)[:2] == [4, 4], "гілка A")
        t3 = Transaction.create_signed(bob, alice.address, 5, 1, 0)
        send(n3, t3)                                  
        mine(n3, alice.address)                        
        mine(n3, alice.address)
        table(urls, "2. РОЗГАЛУЖЕННЯ: вузли 1-2 на висоті 4, відключений вузол 3 на висоті 5 з іншою вершиною")
        print(f"    транзакція t2 ({t2.txid[:10]}...) є лише в гілці A, t3 ({t3.txid[:10]}...) лише в гілці B")

        print("\n>>> Зв'язок відновлюється: вузол 3 повертається в мережу")
        request_json(n3 + "/network", "POST", {"online": True})
        wait_until(lambda: heights(urls) == [5, 5, 5] and len({status(u)["tip"] for u in urls}) == 1,
                   "вузли не узгодились")
        table(urls, "3. УЗГОДЖЕННЯ: усі перейшли на ланцюг із більшою роботою (гілка B)")
        pool = request_json(n1 + "/mempool")["transactions"]
        ids = [Transaction.from_dict(t).txid for t in pool]
        print(f"    t2 повернулась у мемпул вузла 1 після програшу своєї гілки: {t2.txid in ids}")
        for u in urls:
            assert request_json(u + "/validate")["valid"]
        print("    повна перевірка ланцюга пройшла на всіх вузлах")

        mine(n1, alice.address)
        wait_until(lambda: heights(urls) == [6, 6, 6], "блок 6")
        confirmed = request_json(n1 + "/proof/" + t2.txid)["block_index"]
        print(f"\n4. t2 тепер підтверджена в блоці {confirmed} на всіх вузлах: транзакція не зникла.")
        table(urls, "Підсумок")
    finally:
        stop_cluster(procs)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
