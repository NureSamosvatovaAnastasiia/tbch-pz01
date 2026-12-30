import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from minichain.client import RemoteError, request_json


def start_cluster(count=3, base_port=5001, data_root="data", difficulty=12, block_time=10,
                  adjust_interval=10, quiet=False):
    urls = [f"http://127.0.0.1:{base_port + i}" for i in range(count)]
    procs = []
    for i, url in enumerate(urls):
        others = [u for u in urls if u != url]
        cmd = [sys.executable, "-m", "minichain", "node",
               "--port", str(base_port + i), "--data", os.path.join(data_root, f"node{i + 1}"),
               "--name", f"node{i + 1}", "--initial-difficulty", str(difficulty),
               "--block-time", str(block_time), "--adjust-interval", str(adjust_interval),
               "--peers", *others]
        out = subprocess.DEVNULL if quiet else None
        procs.append(subprocess.Popen(cmd, cwd=ROOT, stdout=out, stderr=out))
    for url in urls:
        deadline = time.time() + 15
        while True:
            try:
                request_json(url + "/status", timeout=1)
                break
            except RemoteError:
                if time.time() > deadline:
                    stop_cluster(procs)
                    raise RuntimeError(f"node {url} did not start (is the port busy?)")
                time.sleep(0.1)
    return procs, urls


def stop_cluster(procs):
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
