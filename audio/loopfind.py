#!/usr/bin/env python3
"""Music loop finder + audio analysis (offline, no API calls). AI-facing: ONE JSON object on stdout.

    python3 ../_tools/audio/loopfind.py loop IN.mp3 OUT.wav [--xfade 0.75] [--min-len-frac 0.55]   # seamless loop
    python3 ../_tools/audio/loopfind.py analyze FILE [--loop]       # bpm, tempo stability, loudness, motif score (+ seam)
    python3 ../_tools/audio/loopfind.py seam FILE                   # does FILE loop cleanly back to its start?
    python3 ../_tools/audio/loopfind.py selftest

Extracted from Go Commando/tools/gen_audio.py (its find_loop / seam_check / music_metrics, used to pick A/B music
takes and build the shipped loops). find_loop picks the loop start after any soft intro, then the end whose next
6 s match the music after the start (onset rhythm + 7-band spectrum, whole bars, before any fade-out), refines it
to ~1.5 ms and scores each candidate by an equal-power crossfaded seam test. Use it on ElevenLabs music originals
produced by eleven_music.py (preserve the original; write OUT elsewhere), then encode/normalise as the game needs.
Needs numpy and ffmpeg (env FFMPEG, default /opt/homebrew/bin/ffmpeg). Waveform checks do not certify musical seams:
listen before approval.
"""
import argparse, json, os, re, subprocess, sys, tempfile
from pathlib import Path

import numpy as np

FFMPEG = os.environ.get("FFMPEG", "/opt/homebrew/bin/ffmpeg")
SR = 44100


def ff(*args):
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-y", *args], capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace")[-800:])
    return r


def load(p, af=None, sr=SR):
    a = ["-i", str(p)] + (["-af", af] if af else []) + ["-f", "f32le", "-ac", "2", "-ar", str(sr), "-"]
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", *a], capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace")[-500:])
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).astype(np.float64)


def save_wav(x, p, af=None):
    p = Path(p)
    args = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-f", "f32le", "-ac", "2", "-ar", str(SR), "-i", "-"]
    if af: args += ["-af", af]
    args += ["-c:a", "pcm_f32le", str(p)]
    r = subprocess.run(args, input=x.astype(np.float32).tobytes(), capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode(errors="replace")[-500:])


def export(wav, base, music=False):
    base.parent.mkdir(parents=True, exist_ok=True)
    ff("-i", str(wav), "-c:a", "aac", "-b:a", "160k" if music else "128k", "-movflags", "+faststart", str(base) + ".m4a")
    ff("-i", str(wav), "-ar", "48000", "-c:a", "libopus", "-b:a", "112k" if music else "96k", str(base) + ".ogg")


def db(v):
    return 20 * np.log10(max(float(v), 1e-9))


def lufs(x):
    """Integrated loudness via ffmpeg ebur128 (works for >=0.4 s)."""
    t = Path(tempfile.mkdtemp()) / "l.wav"
    save_wav(x, t)
    e = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-i", str(t), "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    m = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", e)
    try: return float(m[-1])
    except (ValueError, IndexError): return None


def win_rms_max(x, win=0.05):
    m = x.mean(1)
    n = max(1, int(win * SR))
    if len(m) < n: return db(np.sqrt(np.mean(m ** 2)))
    c = np.cumsum(np.concatenate([[0], m ** 2]))
    return db(np.sqrt(((c[n:] - c[:-n]) / n).max()))


def mean_rms(x):
    return db(np.sqrt(np.mean(x.mean(1) ** 2)))


# ---------------------------------------------------------------- analysis
def stft_mag(m, sr, n=2048, hop=512):
    if len(m) < n: m = np.pad(m, (0, n - len(m)))
    frames = np.lib.stride_tricks.sliding_window_view(m, n)[::hop]
    return np.abs(np.fft.rfft(frames * np.hanning(n), axis=1)), np.fft.rfftfreq(n, 1 / sr), hop / sr


def band_share(x):
    """Energy share above 6 kHz and in 1-4 kHz (SFX space)."""
    S, f, _ = stft_mag(x.mean(1)[::1], SR, 4096, 2048)
    P = (S ** 2).sum(0); tot = P[f > 30].sum() + 1e-12
    return float(P[f > 6000].sum() / tot), float(P[(f >= 1000) & (f <= 4000)].sum() / tot)


def onset_env(m, sr=22050, hop=256):
    S, f, dt = stft_mag(m, sr, 1024, hop)
    L = np.log1p(S * 10)
    flux = np.maximum(0, np.diff(L, axis=0)).sum(1)
    flux = np.concatenate([[0], flux])
    flux -= np.convolve(flux, np.ones(16) / 16, mode="same")
    return np.maximum(flux, 0), dt


def tempo(env, dt, lo=70, hi=200):
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1:]
    lags = np.arange(len(ac)) * dt
    ok = (lags >= 60 / hi) & (lags <= 60 / lo)
    idx = np.where(ok)[0]
    # weight toward 100-170 BPM (perceptual prior)
    bpm = 60 / lags[idx]
    w = np.exp(-0.5 * (np.log2(bpm / 140) / 0.7) ** 2)
    best = idx[np.argmax(ac[idx] * w)]
    # parabolic refine
    if 0 < best < len(ac) - 1:
        a, b, c = ac[best - 1:best + 2]; d = 0.5 * (a - c) / (a - 2 * b + c + 1e-12)
    else: d = 0
    bpm = 60 / ((best + d) * dt)
    return bpm / 2 if bpm > 185 else bpm


def music_metrics(x, bpm_hint=None):
    """Objective metrics used for A/B picks and AUDIO.md."""
    m22 = x.mean(1)[::2]
    env, dt = onset_env(m22)
    bpm = tempo(env, dt)
    # tempo steadiness: tempo in 12 s windows
    w = int(12 / dt); bpms = []
    for s in range(0, max(1, len(env) - w), w // 2):
        seg = env[s:s + w]
        if len(seg) > w * 0.8: bpms.append(tempo(seg, dt))
    bpms = np.array(bpms) if bpms else np.array([bpm])
    # fold octave errors toward the global value
    bpms = np.where(bpms > bpm * 1.5, bpms / 2, np.where(bpms < bpm / 1.5, bpms * 2, bpms))
    agree = np.abs(bpms / bpm - 1) < 0.03
    tempo_stab = float(agree.mean())                      # share of 12 s windows that agree with the global tempo
    tempo_dev = float(np.std(bpms[agree])) if agree.any() else float(np.std(bpms))
    # loudness consistency: RMS in 3 s windows (dB) std
    n3 = 3 * SR; mm = x.mean(1)
    r3 = [db(np.sqrt(np.mean(mm[i:i + n3] ** 2))) for i in range(0, len(mm) - n3, n3 // 2)]
    loud_std = float(np.std(r3)) if r3 else 0.0
    hi, mid = band_share(x)
    # motif strength in first 8 bars: chroma repetition between bars 1-4 and 5-8 + chroma peakiness
    bar = 4 * 60 / bpm
    seg = x[: int(min(len(x), 8.3 * bar * SR))].mean(1)[::2]
    S, f, dts = stft_mag(seg, 22050, 4096, 1024)
    ok = (f > 150) & (f < 2000)
    pc = (np.round(12 * np.log2(f[ok] / 440)) % 12).astype(int)
    C = np.zeros((S.shape[0], 12))
    for k in range(12): C[:, k] = (S[:, ok][:, pc == k] ** 2).sum(1)
    C /= C.sum(1, keepdims=True) + 1e-12
    fpb = max(1, int(round(bar / dts)))
    bars = [C[i * fpb:(i + 1) * fpb].mean(0) for i in range(min(8, len(C) // fpb))]
    rep = 0.0
    if len(bars) >= 8:
        a = np.concatenate(bars[:4]); b = np.concatenate(bars[4:8])
        rep = float(np.corrcoef(a, b)[0, 1])
    peak = float(np.mean(np.sort(C, axis=1)[:, -3:].sum(1)))   # share of energy in top-3 pitch classes
    motif = 0.6 * rep + 0.4 * (peak - 0.25) / 0.75
    return {"bpm": round(float(bpm), 1), "tempo_dev_bpm": round(tempo_dev, 2), "tempo_stability": round(tempo_stab, 2), "loud_std_db": round(loud_std, 2),
            "hf_share_6k": round(hi, 4), "sfx_band_share_1_4k": round(mid, 3), "motif_rep": round(rep, 3),
            "motif_score": round(float(motif), 3)}


def seam_check(y):
    """Play y twice back to back and measure the wrap: click ratio, level jump, spectral match."""
    m = y.mean(1)
    d = np.abs(np.diff(m))
    p999 = np.percentile(d, 99.9) + 1e-9
    seam_jump = abs(m[0] - m[-1])
    click = float(seam_jump / p999)
    n = int(0.5 * SR)
    def jump(a, b): return abs(db(np.sqrt(np.mean(a ** 2))) - db(np.sqrt(np.mean(b ** 2))))
    lvl = jump(m[-n:], m[:n])
    # how big are ordinary jumps inside the file at the same window size? (seam must not stand out)
    rng = np.random.default_rng(0)
    pts = rng.integers(n, len(m) - n, 300) if len(m) > 3 * n else []
    internal = [jump(m[p - n:p], m[p:p + n]) for p in pts]
    p95 = float(np.percentile(internal, 95)) if len(internal) else 0.0
    nn = min(len(m) // 3, int(1.0 * SR))
    a, _, _ = stft_mag(m[-nn:], SR, 2048, 1024); b, _, _ = stft_mag(m[:nn], SR, 2048, 1024)
    va, vb = np.log1p(a.mean(0)), np.log1p(b.mean(0))
    spec = float(np.dot(va, vb) / (np.linalg.norm(va) * np.linalg.norm(vb) + 1e-12))
    return {"click_ratio": round(click, 3), "level_jump_db": round(float(lvl), 2), "internal_jump_p95_db": round(p95, 2),
            "spectral_match": round(spec, 4), "ok": bool(click < 1.0 and lvl <= max(2.0, p95) and spec > 0.95)}


# ---------------------------------------------------------------- loop building
def find_loop(x, min_len_frac=0.55, xfade=0.75):
    """Return (S, E) sample indices: loop audio[S:E], with audio[E:E+X] crossfaded into the head.
    E chosen so the music after E matches the music after S (onset rhythm + spectral envelope), on whole bars."""
    m22 = x.mean(1)[::2]
    env, dt = onset_env(m22)
    bpm = tempo(env, dt)
    bar = 4 * 60 / bpm
    D = len(x) / SR
    # S: end of any soft intro -> first frame whose 1 s RMS >= 70% (in dB terms -3) of median, snapped to strongest onset nearby
    hop = 0.05; rr = []
    mm = x.mean(1)
    for i in range(0, int((D - 1) / hop)):
        s = int(i * hop * SR); rr.append(db(np.sqrt(np.mean(mm[s:s + SR] ** 2))))
    rr = np.array(rr); med = np.median(rr)
    i0 = int(np.argmax(rr >= med - 3)) if (rr >= med - 3).any() else 0
    s_guess = max(0.0, i0 * hop)
    k0 = int(s_guess / dt); k1 = k0 + int(60 / bpm / dt) + 1
    k = k0 + int(np.argmax(env[k0:k1])) if k1 < len(env) else k0
    S_t = k * dt if env[k] > 0 else s_guess
    S_t = min(S_t, 12.0)
    W = 6.0
    nW = int(W / dt)
    kS = int(S_t / dt)
    refE = env[kS:kS + nW]
    Sspec, f, _ = stft_mag(m22, 22050, 1024, 256)
    bands = np.log1p(np.stack([Sspec[:, (f >= lo) & (f < hi)].sum(1) for lo, hi in
                               [(30, 120), (120, 300), (300, 700), (700, 1500), (1500, 3000), (3000, 6000), (6000, 11000)]], 1))
    refB = bands[kS:kS + nW]
    # exclude any fade-out / outro: last point where 1 s RMS is still within 3 dB of the median of the second half
    med2 = np.median(rr[len(rr) // 2:])
    alive = np.where(rr >= med2 - 3)[0]
    D_eff = min(D, (alive[-1] * hop + 1.0) if len(alive) else D)
    e_lo = S_t + max(min_len_frac * (D_eff - S_t), 16 * 60 / bpm)
    e_hi = D_eff - xfade - W - 0.2
    if e_hi <= e_lo:
        e_hi = D - xfade - 0.3; W = max(1.0, min(W, e_hi - S_t)); nW = int(W / dt)
        refE = env[kS:kS + nW]; refB = bands[kS:kS + nW]
    cands = []
    for kE in range(int(e_lo / dt), int(e_hi / dt)):
        cand = env[kE:kE + nW]; cb = bands[kE:kE + nW]
        if len(cand) < nW or len(refE) < nW: break
        c1 = np.corrcoef(refE, cand)[0, 1]
        c2 = np.corrcoef(refB.ravel(), cb.ravel())[0, 1]
        L = (kE - kS) * dt
        barerr = abs(L / bar - round(L / bar))
        cands.append((c1 + c2 - 1.5 * barerr + 0.4 * (L / D), kE, c1, c2))
    cands.sort(key=lambda c: -c[0])
    picked = []
    for c in cands:                      # top candidates at least 0.5 s apart
        if all(abs(c[1] - p[1]) * dt > 0.5 for p in picked): picked.append(c)
        if len(picked) >= 12: break
    S_i = int(S_t * SR)
    fine_hop = 32
    def fenv(a, b):
        e, _ = onset_env(x[a:b].mean(1)[::2], 22050, fine_hop)
        return e
    ref = fenv(S_i, S_i + 2 * SR)
    r = int(0.03 * SR)
    best = None
    for sc, kE, c1, c2 in picked:
        E_i = int(kE * dt * SR)
        win = fenv(E_i - r, E_i + r + 2 * SR)
        cc = [np.dot(ref, win[o:o + len(ref)]) for o in range(0, len(win) - len(ref))]
        E_i = E_i - r + int(int(np.argmax(cc)) * fine_hop * 2)
        sm = seam_check(make_loop(x, S_i, E_i, xfade))
        v = sc + (2.0 if sm["ok"] else 0.0) + 3.0 * sm["spectral_match"] - 0.2 * sm["level_jump_db"] - 0.3 * sm["click_ratio"]
        if best is None or v > best[0]:
            best = (v, E_i, c1, c2)
    _, E_i, c1, c2 = best
    return S_i, E_i, {"bpm": round(float(bpm), 1), "loop_start_s": round(S_i / SR, 3), "loop_end_s": round(E_i / SR, 3),
                      "loop_len_s": round((E_i - S_i) / SR, 3), "loop_bars": round((E_i - S_i) / SR / bar, 2),
                      "match_onset": round(float(c1), 3), "match_spectral": round(float(c2), 3),
                      "candidates_checked": len(picked), "source_usable_end_s": round(D_eff, 2)}


def make_loop(x, S_i, E_i, xfade):
    X = int(xfade * SR)
    X = min(X, len(x) - E_i)
    t = np.linspace(0, np.pi / 2, X)[:, None]
    head = x[E_i:E_i + X] * np.cos(t) + x[S_i:S_i + X] * np.sin(t)   # equal power
    return np.concatenate([head, x[S_i + X:E_i]])


def emit(result, problems=(), next_actions=(), code=None, **kw):
    d = {"result": result, "problems": list(problems), "next_actions": list(next_actions)}
    d.update(kw)
    print(json.dumps(d, indent=1))
    sys.exit(code if code is not None else (0 if result in ("PASS", "WARN") else 1))


def selftest():
    """Synthetic 2-bar-pattern track at 120 BPM: the loop must be bar-aligned and seam-clean, and a hard cut must fail
    seam_check. Known limit (kept from the original): with a slow linear fade-in (LOOPFIND_INTRO=1) the start can land
    inside the ramp and the loop length stops being whole bars; real ElevenLabs takes were fine in Go Commando."""
    rng = np.random.default_rng(1)
    beat = int(SR * 0.5); n = SR * 40
    x = np.zeros(n)
    t = np.arange(int(0.08 * SR)) / SR
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 40)
    hat = rng.normal(0, 0.3, int(0.03 * SR)) * np.exp(-np.arange(int(0.03 * SR)) / 300)
    notes = [220, 262, 330, 392, 330, 262, 294, 247]
    for k in range(n // beat - 1):
        s = k * beat
        x[s:s + len(kick)] += kick * (0.9 if k % 4 == 0 else 0.6)
        x[s + beat // 2:s + beat // 2 + len(hat)] += hat
        tt = np.arange(beat) / SR
        x[s:s + beat] += 0.15 * np.sin(2 * np.pi * notes[k % 8] * tt) * np.exp(-tt * 3)
    x[:2 * SR] *= np.linspace(0.05, 1, 2 * SR) if os.environ.get("LOOPFIND_INTRO") else 1.0
    st = np.stack([x, x], 1) * 0.5
    S_i, E_i, info = find_loop(st)
    y = make_loop(st, S_i, E_i, 0.75)
    seam = seam_check(y)
    bars = info["loop_bars"]
    cut = seam_check(st[int(3.3 * SR):int(17.1 * SR)] * np.linspace(1, 0.2, int(17.1 * SR) - int(3.3 * SR))[:, None])
    ok = abs(info["bpm"] - 120) < 3 and abs(bars - round(bars)) < 0.1 and seam["ok"] and not cut["ok"]
    emit("PASS" if ok else "FAIL", [] if ok else [{"code": "SELFTEST", "where": "find_loop", "detail": json.dumps(info),
                                                   "fix": "see loopfind.py selftest()"}], loop=info, seam=seam, hard_cut_rejected=not cut["ok"])


def main():
    if sys.argv[1:2] == ["selftest"]:
        return selftest()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("loop"); p.add_argument("src"); p.add_argument("out")
    p.add_argument("--xfade", type=float, default=0.75); p.add_argument("--min-len-frac", type=float, default=0.55)
    p = sp.add_parser("analyze"); p.add_argument("src"); p.add_argument("--loop", action="store_true")
    p = sp.add_parser("seam"); p.add_argument("src")
    try:
        a = ap.parse_args()
    except SystemExit as e:
        sys.exit(2 if e.code else 0)
    if not os.path.exists(a.src):
        emit("FAIL", [{"code": "BAD_INPUT", "where": a.src, "detail": "not found", "fix": "fix the path"}], code=2)
    if os.path.abspath(getattr(a, "out", "")) == os.path.abspath(a.src):
        emit("FAIL", [{"code": "BAD_INPUT", "where": a.out, "detail": "OUT would overwrite the original", "fix": "write elsewhere"}], code=2)
    x = load(a.src)
    if a.cmd == "analyze":
        res = {"seconds": round(len(x) / SR, 2), "lufs": lufs(x), "peak_dbfs": round(db(np.abs(x).max()), 2),
               "max_50ms_rms_dbfs": round(win_rms_max(x), 2), **music_metrics(x)}
        if a.loop:
            res["seam"] = seam_check(x)
        emit("PASS", next_actions=["listen before approving"], analysis=res)
    if a.cmd == "seam":
        s = seam_check(x)
        emit("PASS" if s["ok"] else "FAIL", [] if s["ok"] else [{"code": "SEAM", "where": a.src, "detail": json.dumps(s),
             "fix": "rebuild with `loopfind.py loop` from the original"}], seam=s)
    S_i, E_i, info = find_loop(x, a.min_len_frac, a.xfade)
    y = make_loop(x, S_i, E_i, a.xfade)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    save_wav(y, a.out)
    s = seam_check(y)
    emit("PASS" if s["ok"] else "WARN", [] if s["ok"] else [{"code": "SEAM_WEAK", "where": a.out, "detail": json.dumps(s),
         "fix": "try --xfade 1.0 or another take; listen to the wrap"}], next_actions=["listen to the wrap point twice"],
         loop=info, seam=s, out=a.out)


if __name__ == "__main__":
    main()
