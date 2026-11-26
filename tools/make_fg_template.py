#!/usr/bin/env python3
"""Build a function-generator (arbitrary waveform) template from an RV template histogram.

  - drops the pre-trigger region: waveform starts at the signal onset (sample 0 = onset),
    so the generator's SYNC/trigger output lines up with the pulse start
  - extends the truncated tail with a 2-exponential fit of the end of the template,
    blended into the data, until it decays to --end-frac of the peak, then cosine-tapers to 0
  - baseline subtracted, peak normalized to 1.0

Template histograms are sampled at 100 kHz (10 us/sample).

Usage: make_fg_template.py [--root T000576.root] [--hist htmp00] [--out fg_htmp00]
Output: <out>.csv (one value per line), <out>.png (check plot)
"""
import argparse

import numpy as np
import uproot
from scipy.optimize import curve_fit

DT_US = 10.0  # template sample interval [us]


def find_onset(v, nbase=30, nsig=5.0):
    """Last baseline sample before the rising edge."""
    base = v[:nbase]
    m, s = base.mean(), max(base.std(), 1e-9)
    ipk = int(np.argmax(v))
    # first sample (before the peak) clearly above baseline, walk back to where it's still baseline
    i = int(np.argmax(v[:ipk] > m + nsig * s))
    while i > 0 and v[i - 1] > m + s:
        i -= 1
    return i - 1 if i > 0 else 0, m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="tools/templates/T000576.root")
    ap.add_argument("--hist", default="htmp00")
    ap.add_argument("--out", default="tools/templates/fg_htmp00")
    ap.add_argument("--fit-from", type=int, default=1300, help="tail fit start [sample]")
    ap.add_argument("--blend", type=int, default=200, help="data->fit blend length [samples]")
    ap.add_argument("--end-frac", type=float, default=1e-3, help="extend until tail < frac*peak")
    ap.add_argument("--taper", type=int, default=500, help="final cosine taper to 0 [samples]")
    a = ap.parse_args()

    v = uproot.open(a.root)[a.hist].values().astype(float)
    n = len(v)
    onset, base = find_onset(v)
    v = v - base

    # tail fit: A exp(-t/t1) + B exp(-t/t2), t relative to fit start
    x = np.arange(a.fit_from, n) - a.fit_from
    y = v[a.fit_from:]
    model = lambda t, A, t1, B, t2: A * np.exp(-t / t1) + B * np.exp(-t / t2)
    p, _ = curve_fit(model, x, y, p0=[0.2 * y[0], 500, 0.8 * y[0], 2500], maxfev=20000)
    resid = y - model(x, *p)
    tslow = max(p[1], p[3])

    peak = v.max()
    # length of extension so the fitted tail falls below end_frac*peak
    t = np.arange(a.fit_from, a.fit_from + 200000) - a.fit_from
    tail = model(t, *p)
    iend = a.fit_from + int(np.argmax(tail < a.end_frac * peak)) + a.taper
    full_fit = model(np.arange(iend) - a.fit_from, *p)

    w = np.concatenate([v, np.zeros(iend - n)])
    # blend last `blend` samples of data into the fit, then pure fit
    b0 = n - a.blend
    k = np.linspace(0, 1, a.blend)
    w[b0:n] = (1 - k) * v[b0:n] + k * full_fit[b0:n]
    w[n:] = full_fit[n:]
    # cosine taper to exactly zero at the end
    w[-a.taper:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, a.taper)))

    w = w[onset:]
    w[0] = 0.0
    w /= w.max()

    np.savetxt(a.out + ".csv", w, fmt="%.6f")

    print(f"hist {a.hist}: onset sample {onset} (cut {onset} pre-trigger samples), baseline {base:.2f}")
    print(f"tail fit [{a.fit_from},{n}): A={p[0]:.1f} t1={p[1]*DT_US/1e3:.2f}ms "
          f"B={p[2]:.1f} t2={p[3]*DT_US/1e3:.2f}ms  resid rms={resid.std():.2f} ({resid.std()/peak:.1e} of peak)")
    print(f"output: {len(w)} points x {DT_US:g} us = {len(w)*DT_US/1e3:.2f} ms "
          f"(max rep rate {1e6/(len(w)*DT_US):.2f} Hz), peak at {np.argmax(w)*DT_US/1e3:.2f} ms")
    print(f"  -> {a.out}.csv  (sample rate for AWG: {1e6/DT_US:g} Sa/s)")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    tt = np.arange(len(w)) * DT_US / 1e3
    orig = (v[onset:] / v.max())
    fig, ax = plt.subplots(1, 3, figsize=(16, 4.5))
    for i, (xl, logy) in enumerate([(None, False), ((0, 1.0), False), (None, True)]):
        ax[i].plot(tt, w, label="FG template")
        ax[i].plot(tt[:len(orig)], orig, "--", label=f"{a.hist} (onset-aligned)")
        ax[i].axvline((n - onset) * DT_US / 1e3, color="gray", ls=":", label="original end")
        if xl: ax[i].set_xlim(*xl)
        if logy: ax[i].set_yscale("log"); ax[i].set_ylim(1e-4, 1.5)
        ax[i].set_xlabel("time from onset [ms]"); ax[i].grid(alpha=0.3)
    ax[0].legend(); ax[0].set_title("full"); ax[1].set_title("rise (first 1 ms)"); ax[2].set_title("log scale")
    plt.tight_layout()
    plt.savefig(a.out + ".png", dpi=90)


if __name__ == "__main__":
    main()
