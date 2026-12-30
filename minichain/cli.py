import argparse
import sys
import time

from .client import RemoteError, request_json
from .crypto import Wallet, is_address
from .light_client import HttpSource, LightClient
from .node import Node
from .params import Params
from .transaction import Transaction

DEFAULT_NODE = "http://127.0.0.1:5001"


def _resolve_address(value: str) -> str:
    if is_address(value):
        return value
    try:
        return Wallet.load(value).address
    except (OSError, ValueError, KeyError):
        sys.exit(f"'{value}' is neither a valid address nor a wallet file")


def _short(h: str, n: int = 12) -> str:
    return h[:n] + "..."


def cmd_wallet(args):
    if args.action == "new":
        w = Wallet.generate()
        w.save(args.file)
        print(f"wallet saved to {args.file}  (keep it secret, do not commit it)")
        print(f"address: {w.address}")
    else:
        w = Wallet.load(args.file)
        print(f"address:    {w.address}\npublic key: {w.public_hex}")


def cmd_node(args):
    params = Params(initial_difficulty=args.initial_difficulty, target_block_time=args.block_time,
                    adjust_interval=args.adjust_interval)
    node = Node(args.host, args.port, args.data, params, peers=args.peers, name=args.name, verbose=True)
    try:
        node.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping node")
        node.shutdown()


def cmd_send(args):
    wallet = Wallet.load(args.wallet)
    to = _resolve_address(args.to)
    acct = request_json(f"{args.node}/account/{wallet.address}")
    tx = Transaction.create_signed(wallet, to, args.amount, args.fee, acct["pending_nonce"])  # підпис локально
    res = request_json(f"{args.node}/transactions", "POST", tx.to_dict())
    print(f"accepted, txid {res['txid']}")


def cmd_mine(args):
    address = _resolve_address(args.address)
    for _ in range(args.count):
        t0 = time.time()
        res = request_json(f"{args.node}/mine", "POST", {"address": address}, timeout=3600)
        print(f"block {res['index']} mined in {time.time() - t0:.2f}s: hash {_short(res['hash'])}, "
              f"difficulty {res['difficulty']} bits, nonce {res['nonce']}, {res['transactions']} tx")


def cmd_chain(args):
    data = request_json(f"{args.node}/chain")
    print(f"height {data['height']}")
    print(f"{'#':>4}  {'hash':<15} {'prev':<15} {'diff':>4} {'tx':>3}  time")
    for b in data["blocks"]:
        h = b["header"]
        stamp = time.strftime("%H:%M:%S", time.localtime(h["timestamp"]))
        print(f"{h['index']:>4}  {_short(b['hash']):<15} {_short(h['prev_hash']):<15} {h['difficulty']:>4} "
              f"{len(b['transactions']):>3}  {stamp}")
        if args.full:
            for tx in b["transactions"]:
                kind = "coinbase" if set(tx["sender"]) == {"0"} else tx["sender"][:10] + "..."
                print(f"        {kind:<14} -> {tx['recipient'][:10]}...  amount {tx['amount']} fee {tx['fee']} nonce {tx['nonce']}")


def cmd_balance(args):
    addr = _resolve_address(args.address)
    a = request_json(f"{args.node}/account/{addr}")
    print(f"{addr}\n  balance: {a['balance']}   confirmed txs (nonce): {a['nonce']}   pending outgoing: {a['pending_outgoing']}")


def cmd_mempool(args):
    txs = request_json(f"{args.node}/mempool")["transactions"]
    print(f"{len(txs)} pending transactions")
    for tx in txs:
        print(f"  {tx['sender'][:10]}... -> {tx['recipient'][:10]}...  amount {tx['amount']} fee {tx['fee']} nonce {tx['nonce']}")


def cmd_validate(args):
    r = request_json(f"{args.node}/validate")
    print(("VALID: " if r["valid"] else "INVALID: ") + r["message"])
    sys.exit(0 if r["valid"] else 1)


def cmd_peer(args):
    r = request_json(f"{args.node}/peers", "POST", {"url": args.url})
    print("peers:", ", ".join(r["peers"]))


def cmd_sync(args):
    r = request_json(f"{args.node}/sync", "POST", {}, timeout=60)
    for peer, info in r["results"].items():
        print(f"{peer}: {'SWITCHED' if info['replaced'] else 'no change'}: {info['reason']}")
    if not r["results"]:
        print("no peers")


def cmd_status(args):
    s = request_json(f"{args.node}/status")
    for k, v in s.items():
        print(f"{k:>11}: {v}")


def cmd_verify(args):
    lc = LightClient(Params(initial_difficulty=args.initial_difficulty, target_block_time=args.block_time,
                            adjust_interval=args.adjust_interval), HttpSource(args.node))
    n = lc.sync()
    print(f"light client: verified {n} block headers (stores headers only)")
    r = lc.verify_transaction(args.txid)
    print(("OK: " if r.ok else "FAILED: ") + r.reason + (f" (block {r.block_index}, {r.confirmations} confirmations)" if r.ok else ""))
    sys.exit(0 if r.ok else 1)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="minichain", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def node_arg(sp):
        sp.add_argument("--node", default=DEFAULT_NODE, help=f"URL вузла (за замовчуванням {DEFAULT_NODE})")

    def params_args(sp):
        sp.add_argument("--initial-difficulty", type=int, default=Params.initial_difficulty)
        sp.add_argument("--block-time", type=int, default=Params.target_block_time)
        sp.add_argument("--adjust-interval", type=int, default=Params.adjust_interval)

    sp = sub.add_parser("wallet"); sp.add_argument("action", choices=["new", "show"]); sp.add_argument("file")
    sp.set_defaults(fn=cmd_wallet)

    sp = sub.add_parser("node"); sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=5001); sp.add_argument("--data", default="data/node1")
    sp.add_argument("--peers", nargs="*", default=[]); sp.add_argument("--name"); params_args(sp)
    sp.set_defaults(fn=cmd_node)

    sp = sub.add_parser("send"); node_arg(sp); sp.add_argument("--wallet", required=True)
    sp.add_argument("--to", required=True); sp.add_argument("--amount", type=int, required=True)
    sp.add_argument("--fee", type=int, default=1); sp.set_defaults(fn=cmd_send)

    sp = sub.add_parser("mine"); node_arg(sp); sp.add_argument("--address", required=True, help="адреса або файл гаманця")
    sp.add_argument("--count", type=int, default=1); sp.set_defaults(fn=cmd_mine)

    sp = sub.add_parser("chain"); node_arg(sp); sp.add_argument("--full", action="store_true"); sp.set_defaults(fn=cmd_chain)

    sp = sub.add_parser("balance"); node_arg(sp); sp.add_argument("address", help="адреса або файл гаманця")
    sp.set_defaults(fn=cmd_balance)

    for name, fn in (("mempool", cmd_mempool), ("validate", cmd_validate), ("sync", cmd_sync), ("status", cmd_status)):
        sp = sub.add_parser(name); node_arg(sp); sp.set_defaults(fn=fn)

    sp = sub.add_parser("peer"); node_arg(sp); sp.add_argument("url"); sp.set_defaults(fn=cmd_peer)

    sp = sub.add_parser("verify"); node_arg(sp); sp.add_argument("txid"); params_args(sp); sp.set_defaults(fn=cmd_verify)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.fn(args)
    except RemoteError as e:
        sys.exit(f"error: {e}")
