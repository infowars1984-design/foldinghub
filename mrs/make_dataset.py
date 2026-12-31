"""TOY generator of edited-MRS difference spectra, to build and test the data and model pipeline.
NOT physics-based. Before drawing any scientific conclusion, replace PEAKS with basis spectra simulated by FSL-MRS (fsl_mrs_sim).
Each sample: average of T corrupted transients (input x) vs the clean spectrum (target y), plus the true GABA level.
Usage: python make_dataset.py --n 100000 --transients 64 --out shards/ --seed 1   (run several seeds in parallel)"""
import argparse, os, numpy as np

PPM = np.linspace(1.0, 4.5, 1024)
def lor(c, g):                      # complex Lorentzian, peak height 1; c has shape (...,1)
    return g / (g - 1j * (PPM - c))

def sample(rng, T, p_motion):
    gaba, glx = rng.uniform(0.4, 1.6), rng.uniform(0.5, 2.0)
    lw = rng.uniform(0.04, 0.09)
    clean = gaba * lor(np.array([[3.01]]), lw)[0] - 0.8 * glx * lor(np.array([[3.75]]), 1.5 * lw)[0]
    f = np.cumsum(rng.normal(0, 0.002, T)) + rng.uniform(-0.02, 0.02)      # slow frequency drift (ppm)
    amp, ph = np.ones(T), rng.normal(0, 0.2, T)
    hit = rng.random(T) < p_motion                                          # motion-corrupted transients
    f[hit] += rng.normal(0, 0.1, hit.sum()); ph[hit] += rng.normal(0, 0.8, hit.sum()); amp[hit] = rng.uniform(0.2, 0.8, hit.sum())
    c = f[:, None]
    sig = gaba * lor(3.01 + c, lw) - 0.8 * glx * lor(3.75 + c, 1.5 * lw)
    sig = amp[:, None] * np.exp(1j * ph)[:, None] * sig
    noise = rng.normal(0, 3.0, sig.shape) + 1j * rng.normal(0, 3.0, sig.shape)
    return (sig + noise).mean(0).real, clean.real, gaba

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000); ap.add_argument("--transients", type=int, default=64)
    ap.add_argument("--p-motion", type=float, default=0.15); ap.add_argument("--shard", type=int, default=1000)
    ap.add_argument("--out", default="shards"); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
    rng = np.random.default_rng(a.seed)
    for k in range(0, a.n, a.shard):
        m = min(a.shard, a.n - k); x, y, g = zip(*(sample(rng, a.transients, a.p_motion) for _ in range(m)))
        np.savez_compressed(f"{a.out}/s{a.seed}_{k // a.shard:05d}.npz", ppm=PPM.astype("f4"), x=np.array(x, "f4"), y=np.array(y, "f4"), gaba=np.array(g, "f4"))
        print("wrote shard", k // a.shard)
