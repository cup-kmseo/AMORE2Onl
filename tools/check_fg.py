#!/usr/bin/env python3
"""
check_fg.py -- quick look at one crystal of an 81150A injection run (tools/test_fg.yml)

Per record of the chosen crystal (default 0): phonon baseline / pulse height / peak
position, and the rising edge of the trigger-out square wave in the photon slot.
Prints a table plus a summary, and saves an overlay PNG of the first records.

Usage:
    check_fg.py <file.h5> [--group pedestal|events] [--xtal 0] [--nbase 1000]
                [--nplot 20] [--png out.png]
"""

import argparse
import numpy as np
import h5py


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--group", default="pedestal", choices=["pedestal", "events"])
    ap.add_argument("--xtal", type=int, default=0, help="crystal id (chs['id'])")
    ap.add_argument("--nbase", type=int, default=1000, help="leading samples for the baseline")
    ap.add_argument("--nplot", type=int, default=20)
    ap.add_argument("--png", default=None, help="overlay PNG (default: <file>.xtal<N>.png)")
    a = ap.parse_args()

    with h5py.File(a.file, "r") as f:
        g = f[a.group]
        chs = g["chs"][:]
        rows = np.flatnonzero(chs["id"] == a.xtal)
        if rows.size == 0:
            print(f"no records for crystal {a.xtal} in /{a.group} "
                  f"(ids present: {sorted(set(chs['id'].tolist()))[:16]})")
            return
        ph = g["phonon"][rows, :].astype(np.int64)
        lt = g["photon"][rows, :].astype(np.int64)
        hdr = chs[rows]

    ndp = ph.shape[1]
    trg = hdr["trgbit"] if "trgbit" in hdr.dtype.names else np.zeros(rows.size, dtype=np.uint32)
    print(f"/{a.group}: {rows.size} records of crystal {a.xtal}, ndp={ndp}")
    print(f"  raw range: phonon [{ph.min()}, {ph.max()}]  photon [{lt.min()}, {lt.max()}]"
          "  (65535 or wrap-around jumps => 16-bit truncation)")

    base = np.median(ph[:, :a.nbase], axis=1)
    height = ph.max(axis=1) - base
    peak = ph.argmax(axis=1)

    # Square wave: rising edge = first sample above the midpoint of its own min/max.
    lo, hi = lt.min(axis=1), lt.max(axis=1)
    mid = (lo + hi) / 2
    swing = hi - lo
    edge = np.array([int(np.argmax(r > m)) if s > 0 else -1 for r, m, s in zip(lt, mid, swing)])

    print(f"{'rec':>4} {'ttime[ms]':>12} {'trgbit':>7} {'base':>8} {'height':>8} "
          f"{'peak':>6} {'sq.swing':>8} {'sq.edge':>7}")
    for i in range(rows.size):
        print(f"{i:4d} {hdr['ttime'][i] / 1e6:12.3f} {int(trg[i]):#7x} {base[i]:8.0f} "
              f"{height[i]:8.0f} {peak[i]:6d} {swing[i]:8d} {edge[i]:7d}")

    big = height > 5 * np.std(ph[:, :a.nbase])
    print(f"\nrecords with a pulse (height > 5 sigma of baseline): {big.sum()}/{rows.size}")
    if big.any():
        h = height[big]
        print(f"  pulse height: median {np.median(h):.0f}, min {h.min():.0f}, max {h.max():.0f} ADC")
        d = (peak - edge)[big & (edge >= 0)]
        if d.size:
            print(f"  peak - square edge: median {np.median(d):.0f} samples")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    n = min(a.nplot, rows.size)
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    for i in range(n):
        ax1.plot(ph[i] - base[i], lw=0.7)
        ax2.plot(lt[i], lw=0.7)
    ax1.set_ylabel("phonon - baseline [ADC]")
    ax2.set_ylabel("photon slot (trigger out) [ADC]")
    ax2.set_xlabel("sample")
    ax1.set_title(f"{a.file} /{a.group} crystal {a.xtal}: first {n} records")
    out = a.png or f"{a.file}.xtal{a.xtal}.png"
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    print(f"\nsaved {out}")


if __name__ == "__main__":
    main()
