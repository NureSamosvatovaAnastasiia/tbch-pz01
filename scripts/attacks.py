import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from minichain.chain import Blockchain, ValidationError, check_block_header
from minichain.crypto import Wallet
from minichain.mempool import Mempool
from minichain.merkle import merkle_root
from minichain.miner import build_block, mine_block, mine_next
from minichain.params import Params
from minichain.transaction import Transaction

PARAMS = Params(initial_difficulty=10, adjust_interval=1000)
repelled = []


def header(n, title):
    print("\n" + "=" * 78)
    print(f"АТАКА {n}: {title}")
    print("=" * 78)


def verdict(ok, text):
    repelled.append(ok)
    print(("   ВІДБИТО: " if ok else "  ✗ НЕ ВІДБИТО: ") + text)


def setup():
    chain, pool = Blockchain(PARAMS), Mempool()
    alice, bob, carol, mallory = (Wallet.generate() for _ in range(4))
    for _ in range(3):
        mine_next(chain, alice.address, pool)
    payment = Transaction.create_signed(alice, bob.address, 30, 1, 0)
    assert pool.add(payment, chain)[0]
    mine_next(chain, carol.address, pool)       
    mine_next(chain, carol.address, pool)
    mine_next(chain, carol.address, pool)
    ok, msg = chain.validate()
    print(f"Початковий стан: висота {chain.height}, перевірка ланцюга: {msg}")
    print(f"Баланси: Alice {chain.balance(alice.address)}, Bob {chain.balance(bob.address)}, "
          f"Carol {chain.balance(carol.address)}")
    return chain, pool, alice, bob, carol, mallory, payment


def attack_1(chain, bob, payment):
    header(1, "зміна суми в транзакції старого блоку")
    evil = copy.deepcopy(chain)
    tx = evil.blocks[4].transactions[1]
    print(f"  Зловмисник у блоці 4 змінює суму платежу Alice -> Bob з {tx.amount} на 3000 (хеші не чіпає).")
    tx.amount = 3000
    ok, msg = evil.validate()
    print(f"  Перевірка ланцюга: {msg}")
    verdict(not ok, "зміна даних виявлена")


def attack_2(chain, mallory):
    header(2, "зміна даних з перерахунком хешу цього ж блоку")
    evil = copy.deepcopy(chain)
    victim = evil.blocks[3]
    print(f"  Зловмисник у блоці 3 підміняє отримувача винагороди майнера на себе ({mallory.address[:10]}...),")
    print("  перераховує корінь Меркла і ПЕРЕМАЙНЮЄ цей блок, тож він сам по собі повністю коректний.")
    old_hash = victim.hash
    victim.transactions[0] = Transaction.coinbase(mallory.address, PARAMS.block_reward, victim.index)
    victim.header.merkle_root = merkle_root([t.txid for t in victim.transactions])
    mine_block(victim)
    print(f"  Хеш блоку 3 змінився: {old_hash[:16]}... -> {victim.hash[:16]}...")
    try:
        check_block_header(victim, evil.blocks[2], [b.header for b in evil.blocks[:3]], PARAMS)
        print("  Окремо блок 3 проходить усі перевірки заголовка (хеш, складність, корінь Меркла).")
    except ValidationError as e:
        print(f"  (несподівано) блок 3 не пройшов перевірку: {e}")
    ok, msg = evil.validate()
    print(f"  Перевірка ланцюга: {msg}")
    verdict(not ok and "chain link is broken" in msg,
            "блок 4 досі посилається на СТАРИЙ хеш блоку 3: зв'язок розірваний")

def attack_3(chain, pool, alice, bob, mallory):
    header(3, "транзакція з підробленим підписом")
    # а) Mallory ставить у транзакцію адресу Alice, але підписує СВОЇМ ключем
    forged = Transaction(alice.address, mallory.address, 10, 1, chain.nonce(alice.address),
                         mallory.public_hex, "")
    forged.signature = mallory.sign(forged.signing_bytes())
    ok, why = pool.add(forged, chain)
    print(f"  а) чужий ключ під адресою Alice -> {why}")
    verdict(not ok, "ключ не відповідає адресі відправника")
    # б) публічний ключ Alice, але випадковий підпис
    forged2 = Transaction.create_signed(alice, mallory.address, 10, 1, chain.nonce(alice.address))
    forged2.signature = "ab" * 64
    ok2, why2 = pool.add(forged2, chain)
    print(f"  б) ключ Alice + вигаданий підпис -> {why2}")
    verdict(not ok2, "підпис не проходить перевірку")
    # в) підпис перенесено на іншу транзакцію (змінено суму після підписання)
    real = Transaction.create_signed(alice, bob.address, 1, 1, chain.nonce(alice.address))
    real.amount = 100
    ok3, why3 = pool.add(real, chain)
    print(f"  в) сума змінена після підписання -> {why3}")
    verdict(not ok3, "підпис покриває суму")


def attack_4(chain, pool, alice, bob, carol):
    header(4, "подвійна витрата (дві транзакції, кожна на весь баланс)")
    balance = chain.balance(alice.address)
    full = balance - 1 
    nonce = chain.nonce(alice.address)
    t1 = Transaction.create_signed(alice, bob.address, full, 1, nonce)
    t2 = Transaction.create_signed(alice, carol.address, full, 1, nonce + 1)
    t2_same_nonce = Transaction.create_signed(alice, carol.address, full, 1, nonce)
    print(f"  Баланс Alice: {balance}. Вона надсилає {full} + комісія 1 двічі: Bob і Carol.")
    ok1, why1 = pool.add(t1, chain)
    print(f"  1-ша транзакція (nonce {nonce}) -> {'прийнята' if ok1 else why1}")
    ok2, why2 = pool.add(t2, chain)
    print(f"  2-га (nonce {nonce + 1}) -> {why2}")
    verdict(ok1 and not ok2, "друга транзакція відхилена: баланс враховує вже чекаючу")
    ok3, why3 = pool.add(t2_same_nonce, chain)
    print(f"  2-га з тим самим nonce {nonce} -> {why3}")
    verdict(not ok3, "повторне використання nonce відхилене")
    evil_block = mine_block(build_block(chain, carol.address, [t1, t2]))
    try:
        copy.deepcopy(chain).add_block(evil_block)
        verdict(False, "блок з двома витратами прийнято")
    except ValidationError as e:
        print(f"  Нечесний майнер кладе обидві у блок -> {e}")
        verdict(True, "повна перевірка блоку відхиляє його")
    pool.remove([t1.txid])


def attack_5(chain, pool, payment, carol):
    header(5, "повторне надсилання вже підтвердженої транзакції (replay)")
    print(f"  Транзакція {payment.txid[:12]}... уже в блоці {chain.state.txids[payment.txid]}. Її надсилають знову.")
    ok, why = pool.add(payment, chain)
    print(f"  Мемпул -> {why}")
    verdict(not ok, "копія відхилена")
    evil_block = mine_block(build_block(chain, carol.address, [payment]))
    probe = copy.deepcopy(chain)
    try:
        probe.add_block(evil_block)
        verdict(False, "блок із повтором прийнято")
    except ValidationError as e:
        print(f"  Нечесний майнер вкладає повтор у блок -> {e}")
        verdict(True, "блок відхилено")
    probe.state.txids.clear()   
    try:
        probe.add_block(evil_block)
        verdict(False, "повтор пройшов без перевірки дублікатів")
    except ValidationError as e:
        print(f"  Навіть без перевірки дублікатів -> {e}")
        verdict("bad nonce" in str(e), "транзакцію зупиняє nonce: у Alice він уже збільшений")


def main():
    chain, pool, alice, bob, carol, mallory, payment = setup()
    attack_1(chain, bob, payment)
    attack_2(chain, mallory)
    attack_3(chain, pool, alice, bob, mallory)
    attack_4(chain, pool, alice, bob, carol)
    attack_5(chain, pool, payment, carol)
    ok, msg = chain.validate()
    print("\n" + "=" * 78)
    print(f"Справжній ланцюг після всіх атак: {msg}")
    print(f"Підсумок: відбито {sum(repelled)} з {len(repelled)} перевірок.")
    sys.exit(0 if all(repelled) and ok else 1)


if __name__ == "__main__":
    main()
