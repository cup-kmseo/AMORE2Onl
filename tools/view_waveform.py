#!/usr/bin/env python3
"""
view_waveform.py -- AMORE2Onl HDF5 파형 뷰어: crystal 기록을 하나씩 넘겨 보기

위: phonon, 아래: photon. 제목에 기록 번호 / 이벤트 번호 / crystal id / ttime /
trgbit(조건 이름으로 풀어서) / npulse 표시.

Usage:
    view_waveform.py <file.h5> [options]

Options:
    --group G     events (default) | pedestal
    --xtal ID     이 crystal id 의 기록만 보기
    --start N     시작 기록 번호 (필터 적용 후 기준, default 0)
    --sr US       샘플 간격 [us] (default 10) — 시간축 ms 표시에 사용
    --dly N       pre-trigger 샘플 수 (yml DLY). 주면 트리거 위치에 세로선
    --nbase N     baseline 계산 앞쪽 샘플 수 (default 1000)
    --save DIR    대화형 대신 DIR 에 PNG 저장 (--count 개, default 20)
    --count N

Keys (대화형):
    → / n   다음      ← / p   이전      ↑ / ↓   ±10      Home / End   처음 / 끝
    b       baseline 빼기 on/off       t   x축 ms <-> sample       q   종료

화면이 없는 원격 접속(ssh)에서는 ssh -X 로 접속하거나 --save 를 쓴다.
"""

import argparse
import os
import sys

import numpy as np
import h5py

# trgbit bits 0-7 (AMOREDAQManager::ReadConfigTrgCond); custom conditions use their BIT.
BITNAMES = {0: "RVH", 1: "AMH", 2: "RVL"}


def decode_trgbit(tb):
    tb = int(tb)
    if tb == 0:
        return "0"
    fired = [BITNAMES.get(b, f"b{b}") for b in range(8) if tb & (1 << b)]
    opened = [BITNAMES.get(b, f"b{b}") for b in range(8) if (tb >> 8) & (1 << b)]
    return f"{tb:#x} fired={'+'.join(fired) or '-'} open={'+'.join(opened) or '-'}"


class Viewer:
    def __init__(self, a):
        self.a = a
        self.f = h5py.File(a.file, "r")
        if a.group not in self.f:
            sys.exit(f"no /{a.group} in {a.file} (groups: {list(self.f.keys())})")
        g = self.f[a.group]
        self.chs = g["chs"][:]
        self.ph = g["phonon"]
        self.lt = g["photon"]
        self.evidx = g["index"][:] if "index" in g else None  # first crystal row of each event
        self.rows = np.arange(len(self.chs))
        if a.xtal is not None:
            self.rows = np.flatnonzero(self.chs["id"] == a.xtal)
        if self.rows.size == 0:
            ids = sorted(set(self.chs["id"].tolist()))
            sys.exit(f"no records in /{a.group}" +
                     (f" for crystal {a.xtal} (ids: {ids[:32]})" if a.xtal is not None else ""))
        self.names = self.chs.dtype.names
        self.i = min(max(a.start, 0), self.rows.size - 1)
        self.subbase = True
        self.use_ms = True

    def record(self, k):
        r = int(self.rows[k])
        ph = self.ph[r, :].astype(np.int64)
        lt = self.lt[r, :].astype(np.int64)
        h = self.chs[r]
        ev = int(np.searchsorted(self.evidx, r, side="right") - 1) if self.evidx is not None else -1
        return r, ev, h, ph, lt

    def title(self, r, ev, h):
        parts = [f"{os.path.basename(self.a.file)} /{self.a.group}",
                 f"rec {self.i + 1}/{self.rows.size} (row {r})"]
        if ev >= 0:
            parts.append(f"event {ev}")
        parts.append(f"xtal {int(h['id'])}")
        parts.append(f"ttime {int(h['ttime']) / 1e6:.3f} ms")
        line2 = []
        if "trgbit" in self.names:
            line2.append(f"trgbit {decode_trgbit(h['trgbit'])}")
        if "npulse" in self.names:
            line2.append(f"npulse {int(h['npulse'])}")
        return "  |  ".join(parts) + ("\n" + "  |  ".join(line2) if line2 else "")

    def draw(self, fig, axes):
        r, ev, h, ph, lt = self.record(self.i)
        n = ph.size
        x = np.arange(n) * (self.a.sr * 1e-3 if self.use_ms else 1.0)
        for ax, w, name in ((axes[0], ph, "phonon"), (axes[1], lt, "photon")):
            ax.cla()
            base = float(np.median(w[:self.a.nbase]))
            y = w - base if self.subbase else w
            ax.plot(x, y, lw=0.7, color="C0" if name == "phonon" else "C1")
            ax.set_ylabel(f"{name} [ADC]" + (" - baseline" if self.subbase else ""))
            ax.text(0.01, 0.95, f"baseline {base:.0f}   max {w.max() - base:.0f}   "
                                f"min {w.min() - base:.0f}",
                    transform=ax.transAxes, va="top", fontsize=8,
                    bbox=dict(facecolor="white", alpha=0.7, lw=0))
            if self.a.dly is not None:
                ax.axvline(self.a.dly * (self.a.sr * 1e-3 if self.use_ms else 1.0),
                           color="gray", ls="--", lw=0.8)
            ax.grid(alpha=0.3)
        axes[1].set_xlabel("time [ms]" if self.use_ms else "sample")
        fig.suptitle(self.title(r, ev, h), fontsize=9)
        fig.canvas.draw_idle()

    def on_key(self, e, fig, axes):
        step = {"right": 1, "n": 1, "left": -1, "p": -1, "up": 10, "down": -10}
        if e.key in step:
            self.i = min(max(self.i + step[e.key], 0), self.rows.size - 1)
        elif e.key == "home":
            self.i = 0
        elif e.key == "end":
            self.i = self.rows.size - 1
        elif e.key == "b":
            self.subbase = not self.subbase
        elif e.key == "t":
            self.use_ms = not self.use_ms
        elif e.key == "q":
            import matplotlib.pyplot as plt
            plt.close(fig)
            return
        else:
            return
        self.draw(fig, axes)


def main():
    ap = argparse.ArgumentParser(description="AMORE2Onl waveform viewer")
    ap.add_argument("file")
    ap.add_argument("--group", default="events", choices=["events", "pedestal"])
    ap.add_argument("--xtal", type=int, default=None)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--sr", type=float, default=10.0)
    ap.add_argument("--dly", type=int, default=None)
    ap.add_argument("--nbase", type=int, default=1000)
    ap.add_argument("--save", default=None)
    ap.add_argument("--count", type=int, default=20)
    a = ap.parse_args()

    import matplotlib
    if a.save:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    v = Viewer(a)
    fig, axes = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True)
    fig.subplots_adjust(top=0.88, hspace=0.08)

    if a.save:
        os.makedirs(a.save, exist_ok=True)
        stem = os.path.basename(a.file)
        first = v.i
        last = min(first + a.count, v.rows.size)
        for k in range(first, last):
            v.i = k
            v.draw(fig, axes)
            out = os.path.join(a.save, f"{stem}.{a.group}.rec{k:05d}.png")
            fig.savefig(out, dpi=100)
        print(f"saved {last - first} PNGs to {a.save}")
        return

    if matplotlib.get_backend().lower() == "agg":
        sys.exit("no display for an interactive window (backend Agg): "
                 "connect with ssh -X, or use --save DIR")
    v.draw(fig, axes)
    fig.canvas.mpl_connect("key_press_event", lambda e: v.on_key(e, fig, axes))
    print("keys: ←/→ (p/n) prev/next, ↑/↓ ±10, Home/End, b baseline, t ms/sample, q quit")
    plt.show()


if __name__ == "__main__":
    main()
