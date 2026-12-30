import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterable, Optional, Tuple

from .block import Block
from .chain import Blockchain, ReplaceResult, ValidationError
from .client import RemoteError, request_json
from .crypto import is_address
from .mempool import Mempool
from .miner import build_block, mine_block
from .params import Params
from .transaction import Transaction

PEER_HEADER = "X-Minichain-Peer"


class Node:
    def __init__(self, host: str, port: int, data_dir: str, params: Optional[Params] = None,
                 peers: Iterable[str] = (), name: Optional[str] = None, verbose: bool = False):
        self.params = params or Params()
        self.data_dir = data_dir
        self.chain_file = os.path.join(data_dir, "chain.json")
        self.verbose = verbose
        self.lock = threading.RLock()         
        self.mempool = Mempool()
        self.online = True
        self._abort_mining = threading.Event() 
        self._mining = threading.Lock()

        os.makedirs(data_dir, exist_ok=True)
        if os.path.exists(self.chain_file):
            self.chain = Blockchain.load(self.chain_file, self.params) 
            self._log(f"loaded chain from disk: height {self.chain.height}")
        else:
            self.chain = Blockchain(self.params)

        self.server = ThreadingHTTPServer((host, port), make_handler(self))
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f"http://{host}:{self.port}"
        self.name = name or f"node:{self.port}"
        self.peers = {p.rstrip("/") for p in peers if p.rstrip("/") != self.url}
        self._thread: Optional[threading.Thread] = None

    def serve_forever(self) -> None:
        self._log(f"listening on {self.url}, peers: {sorted(self.peers) or 'none'}")
        self.server.serve_forever()

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._abort_mining.set()
        self.server.shutdown()
        self.server.server_close()

    def _log(self, msg: str) -> None:
        if self.verbose:
            print(f"[{getattr(self, 'name', 'node')}] {msg}", flush=True)

    def _save(self) -> None:
        self.chain.save(self.chain_file)

    def add_peer(self, url: str) -> bool:
        url = url.rstrip("/")
        if not url.startswith("http") or url == self.url:
            return False
        with self.lock:
            self.peers.add(url)
        return True

    def _post_peer(self, peer: str, path: str, payload: dict) -> None:
        try:
            request_json(peer + path, "POST", payload, headers={PEER_HEADER: self.url}, timeout=3)
        except RemoteError as e:
            self._log(f"peer {peer} did not accept {path}: {e}")

    def broadcast(self, path: str, payload: dict, exclude: Optional[str] = None) -> None:
        """Асинхронно розсилає сусідам. Вимкнений вузол (online=False) нічого не розсилає."""
        if not self.online:
            return
        for peer in list(self.peers):
            if peer != exclude:
                threading.Thread(target=self._post_peer, args=(peer, path, payload), daemon=True).start()


    def submit_tx(self, tx_dict: dict, origin: Optional[str] = None) -> Tuple[bool, str]:
        try:
            tx = Transaction.from_dict(tx_dict)
        except ValueError as e:
            return False, f"rejected: malformed transaction: {e}"
        with self.lock:
            ok, reason = self.mempool.add(tx, self.chain)
        if ok:
            self._log(f"tx {tx.txid[:10]}... accepted: {tx.amount} from {tx.sender[:8]} to {tx.recipient[:8]}")
            self.broadcast("/transactions", tx_dict, exclude=origin)
        else:
            self._log(f"tx {tx.txid[:10]}... {reason}")
        return ok, reason if not ok else tx.txid

    def receive_block(self, block_dict: dict, origin: Optional[str] = None) -> Tuple[str, str]:
        try:
            block = Block.from_dict(block_dict)
        except ValueError as e:
            return "rejected", f"malformed block: {e}"
        need_sync = False
        with self.lock:
            if block.index <= self.chain.height:
                same = self.chain.blocks[block.index].hash == block.hash
                return ("known", "already have this block") if same else \
                       ("ignored", "competing block at the same height (a fork); keeping ours until a heavier chain appears")
            if block.index == self.chain.height + 1 and block.header.prev_hash == self.chain.tip.hash:
                try:
                    self.chain.add_block(block)
                except ValidationError as e:
                    self._log(f"block {block.index} rejected: {e}")
                    return "rejected", str(e)
                self.mempool.remove(t.txid for t in block.transactions)
                self.mempool.rebuild(self.chain)
                self._abort_mining.set()
                self._save()
                self._log(f"block {block.index} accepted ({block.hash[:12]}...)")
            else:
                need_sync = True
        if need_sync:
            if not origin:
                return "rejected", "block does not extend our chain and the sender is unknown"
            result = self.sync_with(origin)
            return ("synced", result.reason) if result.replaced else ("rejected", result.reason)
        self.broadcast("/blocks", {"block": block_dict, "from": self.url}, exclude=origin)
        return "accepted", "block added to the chain"

    def sync_with(self, peer: str) -> ReplaceResult:
        """Завантажує ланцюг сусіда й переходить на нього, якщо там більше роботи."""
        try:
            data = request_json(peer.rstrip("/") + "/chain", timeout=15)
            blocks = [Block.from_dict(b) for b in data["blocks"]]
        except (RemoteError, ValueError, KeyError, TypeError) as e:
            return ReplaceResult(False, f"cannot fetch chain from {peer}: {e}")
        with self.lock:
            result = self.chain.try_replace(blocks)
            if result.replaced:
                returned = self.mempool.rebuild(self.chain, extra=result.orphaned)
                self._abort_mining.set()
                self._save()
                result.reason += f"; {len(result.orphaned)} transactions from the losing branch, {returned} returned to the mempool"
                self._log(result.reason)
            tip_dict = self.chain.tip.to_dict()
        if result.replaced:
            self.broadcast("/blocks", {"block": tip_dict, "from": self.url}, exclude=peer)
        else:
            self._log(f"sync with {peer}: {result.reason}")
        return result

    def sync_all(self) -> dict:
        report = {}
        for peer in sorted(self.peers):
            r = self.sync_with(peer)
            report[peer] = {"replaced": r.replaced, "reason": r.reason}
        return report

    def mine(self, miner_address: str, max_seconds: Optional[float] = None) -> Tuple[Optional[Block], str]:
        if not self._mining.acquire(blocking=False):
            return None, "mining is already in progress on this node"
        try:
            with self.lock:
                self._abort_mining.clear()
                txs = self.mempool.select_for_block(self.chain)
                candidate = build_block(self.chain, miner_address, txs)
            deadline = time.time() + max_seconds if max_seconds else None
            stop = lambda: self._abort_mining.is_set() or (deadline is not None and time.time() > deadline)
            started = time.time()
            mined = mine_block(candidate, stop)
            if mined is None:
                return None, "mining aborted (a new block arrived or the time limit was reached)"
            with self.lock:
                if self.chain.tip.hash != mined.header.prev_hash:
                    return None, "the chain tip changed while mining; block discarded"
                self.chain.add_block(mined)
                self.mempool.remove(t.txid for t in mined.transactions)
                self.mempool.rebuild(self.chain)
                self._save()
                block_dict = mined.to_dict()
            self._log(f"mined block {mined.index} in {time.time() - started:.2f}s ({mined.hash[:12]}...)")
            self.broadcast("/blocks", {"block": block_dict, "from": self.url})
            return mined, "mined"
        finally:
            self._mining.release()

    def set_online(self, online: bool) -> dict:
        self.online = online
        self._log("went ONLINE" if online else "went OFFLINE (network partition simulated)")
        if not online:
            return {}
        report = self.sync_all()    
        with self.lock:
            tip = self.chain.tip.to_dict()
        self.broadcast("/blocks", {"block": tip, "from": self.url})  
        return report

    def status(self) -> dict:
        with self.lock:
            return {
                "url": self.url,
                "online": self.online,
                "height": self.chain.height,
                "tip": self.chain.tip.hash,
                "difficulty": self.chain.next_difficulty(),
                "total_work": self.chain.total_work,
                "mempool": len(self.mempool),
                "peers": sorted(self.peers),
            }


def make_handler(node: Node):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  
            pass

        def _send(self, obj, status=200):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 50 * 1024 * 1024:
                raise ValueError("request body too large")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError("JSON object expected")
            return data

        def _peer_origin(self) -> Optional[str]:
            return self.headers.get(PEER_HEADER)

        def _guard(self, fn):
            try:
                fn()
            except (ValueError, KeyError, TypeError) as e:
                self._send({"error": f"bad request: {e}"}, 400)
            except Exception as e:  
                self._send({"error": f"internal error: {e}"}, 500)

        def do_GET(self):
            self._guard(self._get)

        def _get(self):
            path, _, query = self.path.partition("?")
            parts = [p for p in path.split("/") if p]
            if parts == ["status"]:
                return self._send(node.status())
            if parts == ["chain"]:
                with node.lock:
                    return self._send({"height": node.chain.height, "blocks": [b.to_dict() for b in node.chain.blocks]})
            if parts == ["headers"]:
                with node.lock:
                    return self._send({"headers": [dict(b.header.to_dict(), hash=b.hash) for b in node.chain.blocks]})
            if len(parts) == 2 and parts[0] == "block":
                with node.lock:
                    i = int(parts[1])
                    if not 0 <= i <= node.chain.height:
                        return self._send({"error": "no such block"}, 404)
                    return self._send(node.chain.blocks[i].to_dict())
            if len(parts) == 2 and parts[0] in ("account", "balance"):
                addr = parts[1]
                with node.lock:
                    pending = node.mempool.pending_of(addr)
                    return self._send({
                        "address": addr,
                        "balance": node.chain.balance(addr),
                        "nonce": node.chain.nonce(addr),
                        "pending_nonce": node.chain.nonce(addr) + len(pending),
                        "pending_outgoing": node.mempool.pending_cost(addr),
                    })
            if parts == ["mempool"]:
                with node.lock:
                    return self._send({"transactions": [t.to_dict() for t in node.mempool.txs.values()]})
            if parts == ["peers"]:
                return self._send({"peers": sorted(node.peers)})
            if parts == ["validate"]:
                with node.lock:
                    ok, msg = node.chain.validate()
                return self._send({"valid": ok, "message": msg})
            if len(parts) == 2 and parts[0] == "proof":
                with node.lock:
                    proof = node.chain.proof_for(parts[1])
                if proof is None:
                    return self._send({"error": "transaction is not in the chain"}, 404)
                return self._send(proof)
            return self._send({"error": "not found"}, 404)

       
        def do_POST(self):
            self._guard(self._post)

        def _post(self):
            parts = [p for p in self.path.split("?")[0].split("/") if p]
            data = self._body()
            relayed = self._peer_origin()
            if relayed and not node.online and parts in (["transactions"], ["blocks"]):
                return self._send({"error": "node is offline"}, 503)

            if parts == ["transactions"]:
                ok, info = node.submit_tx(data, origin=relayed)
                return self._send({"accepted": ok, "txid" if ok else "reason": info}, 200 if ok else 400)
            if parts == ["blocks"]:
                status, info = node.receive_block(data.get("block"), origin=data.get("from") or relayed)
                return self._send({"status": status, "message": info}, 400 if status == "rejected" else 200)
            if parts == ["peers"]:
                ok = node.add_peer(str(data.get("url", "")))
                return self._send({"added": ok, "peers": sorted(node.peers)}, 200 if ok else 400)
            if parts == ["mine"]:
                if not is_address(data.get("address")):
                    return self._send({"error": "field 'address' must be a valid 40-char address"}, 400)
                block, info = node.mine(str(data.get("address", "")), data.get("max_seconds"))
                if block is None:
                    return self._send({"error": info}, 409)
                return self._send({"message": info, "index": block.index, "hash": block.hash,
                                   "difficulty": block.header.difficulty, "nonce": block.header.nonce,
                                   "transactions": len(block.transactions)})
            if parts == ["sync"]:
                return self._send({"results": node.sync_all()})
            if parts == ["network"]:
                return self._send({"online": bool(data.get("online", True)),
                                   "results": node.set_online(bool(data.get("online", True)))})
            return self._send({"error": "not found"}, 404)

    return Handler
