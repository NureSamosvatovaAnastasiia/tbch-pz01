import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cluster import start_cluster, stop_cluster


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, default=3)
    ap.add_argument("--base-port", type=int, default=5001)
    ap.add_argument("--data", default="data")
    ap.add_argument("--difficulty", type=int, default=16, help="початкова складність, біти")
    ap.add_argument("--block-time", type=int, default=10)
    ap.add_argument("--adjust-interval", type=int, default=10)
    args = ap.parse_args()

    procs, urls = start_cluster(args.nodes, args.base_port, args.data, args.difficulty,
                                args.block_time, args.adjust_interval)
    print("\nМережа запущена:")
    for u in urls:
        print("  ", u)
    print("\nПриклад (в іншому терміналі):")
    print("  python -m minichain wallet new wallets/alice.json")
    print(f"  python -m minichain mine --node {urls[0]} --address wallets/alice.json --count 3")
    print(f"  python -m minichain status --node {urls[-1]}")
    print("\nCtrl+C: зупинити всі вузли\n")
    try:
        while True:
            time.sleep(1)
            if any(p.poll() is not None for p in procs):
                print("один із вузлів завершився, зупиняю решту")
                break
    except KeyboardInterrupt:
        pass
    finally:
        stop_cluster(procs)


if __name__ == "__main__":
    main()
