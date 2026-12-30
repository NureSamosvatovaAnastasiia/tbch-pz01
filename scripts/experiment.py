import argparse
import csv
import math
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from minichain.block import BlockHeader
from minichain.miner import find_nonce


def mine_once(difficulty: int):
    header = BlockHeader(index=1, timestamp=int(time.time()), prev_hash=os.urandom(32).hex(),
                         merkle_root=os.urandom(32).hex(), difficulty=difficulty)
    t0 = time.perf_counter()
    nonce = find_nonce(header)
    return time.perf_counter() - t0, nonce + 1 


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", type=int, nargs="+", default=[8, 12, 16, 20])
    ap.add_argument("--runs", type=int, default=30, help="запусків на рівень (завдання вимагає щонайменше 10)")
    ap.add_argument("--out", default=os.path.join(ROOT, "results"))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    rows, summary = [], []
    for d in args.levels:
        times, tries = [], []
        for run in range(1, args.runs + 1):
            t, n = mine_once(d)
            times.append(t)
            tries.append(n)
            rows.append({"difficulty_bits": d, "run": run, "seconds": f"{t:.6f}", "hashes": n})
        summary.append((d, times, tries))
        print(f"складність {d:>2} бітів ({d / 4:g} hex-нулів): середній час {statistics.mean(times):9.4f} с, "
              f"σ {statistics.stdev(times):8.4f} с, у середньому {statistics.mean(tries):>10,.0f} спроб "
              f"(теорія 2^{d} = {2 ** d:,})", flush=True)

    with open(os.path.join(args.out, "mining_times.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["difficulty_bits", "run", "seconds", "hashes"])
        w.writeheader()
        w.writerows(rows)

    total_t = sum(sum(ts) for _, ts, _ in summary)
    total_n = sum(sum(ns) for _, _, ns in summary)
    rate = total_n / total_t
    print(f"\nШвидкість хешування: {rate:,.0f} хеш/с")
    means = [statistics.mean(ts) for _, ts, _ in summary]
    for (d0, _, _), (d1, _, _), m0, m1 in zip(summary, summary[1:], means, means[1:]):
        print(f"  {d0} -> {d1} бітів (+{d1 - d0}): час зріс у {m1 / m0:.1f} разів (теорія 2^{d1 - d0} = {2 ** (d1 - d0)})")

    
    fig, ax = plt.subplots(figsize=(8, 5.2))
    xs = [d for d, _, _ in summary]
    for d, ts, _ in summary:
        ax.scatter([d] * len(ts), ts, s=14, color="tab:gray", alpha=0.45, zorder=2,
                   label="окремі запуски" if d == xs[0] else None)
  
    def pct(ts, q):
        return sorted(ts)[min(len(ts) - 1, int(q * len(ts)))]
    lower = [m - pct(ts, 0.10) for m, (_, ts, _) in zip(means, summary)]
    upper = [pct(ts, 0.90) - m for m, (_, ts, _) in zip(means, summary)]
    ax.errorbar(xs, means, yerr=[lower, upper], fmt="o-", color="tab:blue",
                capsize=5, lw=2, zorder=3, label="середнє, розкид 10–90 %")
    grid = [min(xs) + i * (max(xs) - min(xs)) / 100 for i in range(101)]
    ax.plot(grid, [2 ** g / rate for g in grid], "--", color="tab:red", zorder=1,
            label=f"теорія: 2^d / {rate / 1e6:.2f} млн хеш/с")
    ax.set_yscale("log")
    ax.set_xticks(xs)
    ax.set_xlabel("складність d, біти (кожні 4 біти = один hex-нуль)")
    ax.set_ylabel("час майнінгу блоку, с (логарифмічна шкала)")
    ax.set_title(f"Час майнінгу залежить від складності експоненційно ({args.runs} запусків на рівень)")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend()
    fig.tight_layout()
    png = os.path.join(args.out, "mining_times.png")
    fig.savefig(png, dpi=150)
    print(f"\nЗбережено: {png}\n           {os.path.join(args.out, 'mining_times.csv')}")


if __name__ == "__main__":
    main()
