"""Internal test tool: replay tests/sample.wav through different engines on a virtual real-time clock.

  python tests/bench.py run NAME --mode stream|legacy|offline [--model M] [--beam B]
                                  [--resample soxr|legacy] [--terms cfg|none] [--pause S] [--step S]
  python tests/bench.py report          # table of all results in tests/out/, WER vs the reference run
  python tests/bench.py resample        # resampler quality check

Latency of a word = (virtual time when it became final) - (time when the word finished sounding).
The virtual clock advances by the *measured* GPU time of every pass, as audio keeps arriving meanwhile.
"""
import argparse
import glob
import json
import os
import sys
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.stdout.reconfigure(encoding="utf-8")

import numpy as np
import soxr

OUT = os.path.join(HERE, "out")
SR = 16000


def load_wav(path):
    w = wave.open(path, "rb")
    ch, rate = w.getnchannels(), w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    return x.reshape(-1, ch), rate


def resample(x, rate, method):
    mono = x.mean(axis=1)
    if method == "soxr":
        return soxr.resample(mono, rate, SR, quality="HQ").astype(np.float32)
    if method == "poly":  # reference-quality offline
        from scipy.signal import resample_poly
        from math import gcd
        g = gcd(rate, SR)
        return resample_poly(mono, SR // g, rate // g).astype(np.float32)
    if method == "legacy":  # what the first version did: per-50ms-chunk interp, no anti-alias filter
        out, step = [], int(rate * 0.05)
        for i in range(0, len(mono), step):
            c = mono[i:i + step]
            if rate % SR == 0:
                k = rate // SR
                out.append(c[: len(c) // k * k].reshape(-1, k).mean(axis=1))
            else:
                t_old = np.arange(len(c)) / rate
                t_new = np.arange(0, len(c) / rate, 1 / SR)
                out.append(np.interp(t_new, t_old, c).astype(np.float32))
        return np.concatenate(out)
    raise ValueError(method)


def norm_words(text):
    import re
    return [w for w in re.sub(r"[^\w\s]", " ", text.lower().replace("ё", "е")).split() if w]


def wer(ref, hyp):
    r, h = norm_words(ref), norm_words(hyp)
    d = np.arange(len(h) + 1)
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def lat_stats(l):
    if not l:
        return {}
    l = np.array(l)
    return dict(mean=float(l.mean()), p50=float(np.median(l)), p90=float(np.percentile(l, 90)), max=float(l.max()))


def fmt(t):
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


class Lines:
    """Same paragraphing rule as the live console."""

    def __init__(self):
        self.lines, self.cur, self.t = [], "", 0.0

    def add(self, words, paused):
        for w in words:
            if not self.cur:
                self.t = w[0]
            self.cur += ("" if not self.cur else " ") + w[2]
            if (len(self.cur) >= 50 and w[2][-1:] in ".?!") or len(self.cur) >= 95:
                self.close()
        if paused:
            self.close()

    def close(self):
        if self.cur:
            self.lines.append((self.t, self.cur))
        self.cur = ""


def get_terms(a, cfg):
    if a.terms == "none":
        return []
    if a.terms == "cfg":
        return cfg["terms"]
    return [t.strip() for t in a.terms.split(",") if t.strip()]


def run_stream(a, audio, model, cfg):
    from stream import Streamer
    terms = get_terms(a, cfg)
    s = Streamer(model, lang=cfg["language"], terms=terms, beam=a.beam, step=a.step, pause=a.pause, prompt_words=a.ctx)
    total = len(audio) / SR
    audio = np.concatenate([audio, np.zeros(int(2.5 * SR), np.float32)])
    end = len(audio) / SR
    virt, fed, lat, dlag, lines, words, slow = 0.0, 0, [], [], Lines(), [], []
    while virt < end:
        tgt = int(min(virt, end) * SR)
        if tgt > fed:
            s.feed(audio[fed:tgt])
            fed = tgt
        t = time.perf_counter()
        ev = s.step()
        d = time.perf_counter() - t
        virt += max(d, 0.1)
        for kind, ws, *rest in ev:
            if kind == "final":
                for w in ws:
                    lat.append(virt - w[1])
                    words.append(w)
                    if virt - w[1] > 4.0:
                        slow.append((w[2], round(w[1], 1), round(virt - w[1], 1)))
                lines.add(ws, bool(rest and rest[0]))
            elif ws:
                dlag.append(virt - ws[-1][1])
    lines.close()
    return lines.lines, lat, dict(draft_lag=lat_stats(dlag), slow_words=slow, **s.stats, audio_sec=total)


def run_legacy(a, audio, model, cfg):
    """Replay of the first version: RMS gate, cut on 0.6 s of 'silence' or every 12 s."""
    FR, SIL, MAXS, MINS, THR = 0.1, 0.6, 12.0, 0.5, 0.004
    fl = int(FR * SR)
    segs, seg, seg_start, silent, ins = [], [], 0.0, 0.0, False
    for i in range(len(audio) // fl):
        fr, tf = audio[i * fl:(i + 1) * fl], (i + 1) * FR
        if float(np.sqrt(np.mean(fr ** 2))) > THR:
            if not ins:
                ins, seg_start = True, max(0.0, tf - FR)
            silent = 0.0
            seg.append(fr)
        elif ins:
            silent += FR
            seg.append(fr)
            if silent >= SIL:
                segs.append((np.concatenate(seg), seg_start, tf)); seg, ins, silent = [], False, 0.0
        if ins and len(seg) * FR >= MAXS:
            segs.append((np.concatenate(seg), seg_start, tf)); seg, ins, silent = [], False, 0.0
    free, lat, lines, comp, forced = 0.0, [], [], 0.0, 0
    for au, st, tc in segs:
        if len(au) / SR < MINS:
            continue
        forced += len(au) / SR >= MAXS - 0.2
        t = time.perf_counter()
        ss, _ = model.transcribe(au, language=cfg["language"], vad_filter=True, condition_on_previous_text=False,
                                 beam_size=1, no_speech_threshold=0.6, word_timestamps=True)
        ss = list(ss)
        d = time.perf_counter() - t
        comp += d
        ready = max(tc, free) + d
        free = ready
        text = " ".join(s.text.strip() for s in ss).strip()
        if text:
            lines.append((st, text))
        for s in ss:
            for w in s.words or []:
                lat.append(ready - (st + w.end))
    return lines, lat, dict(segments=len(segs), forced_12s=int(forced), compute=comp, audio_sec=len(audio) / SR)


def run_offline(a, audio, model, cfg):
    t = time.perf_counter()
    t_ = get_terms(a, cfg)
    terms = ", ".join(t_) + "." if t_ else None
    ss, _ = model.transcribe(audio, language=cfg["language"], beam_size=a.beam, vad_filter=True,
                             condition_on_previous_text=False, initial_prompt=terms)
    lines = [(s.start, s.text.strip()) for s in ss]
    return lines, [], dict(compute=time.perf_counter() - t, audio_sec=len(audio) / SR)


def cmd_run(a):
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    x, rate = load_wav(os.path.join(HERE, "sample.wav"))
    audio = resample(x, rate, a.resample)
    from stream import load_model
    model = load_model(a.model)
    fn = dict(stream=run_stream, legacy=run_legacy, offline=run_offline)[a.mode]
    lines, lat, extra = fn(a, audio, model, cfg)
    os.makedirs(OUT, exist_ok=True)
    text = "\n".join(f"[{fmt(t)}] {s}" for t, s in lines)
    open(os.path.join(OUT, a.name + ".txt"), "w", encoding="utf-8").write(text + "\n")
    meta = dict(name=a.name, mode=a.mode, model=a.model, beam=a.beam, resample=a.resample, terms=a.terms,
                latency=lat_stats(lat), text=" ".join(s for _, s in lines), **extra)
    json.dump(meta, open(os.path.join(OUT, a.name + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(text)
    print("\n", json.dumps({k: v for k, v in meta.items() if k != "text"}, ensure_ascii=False))


def cmd_report(a):
    rs = [json.load(open(f, encoding="utf-8")) for f in sorted(glob.glob(os.path.join(OUT, "*.json")))]
    ref = next((r for r in rs if r["name"] == a.ref), None)
    print(f"{'run':26} {'words':>5} {'WERvsRef':>8} | {'lat mean':>8} {'p50':>5} {'p90':>5} {'max':>5} | {'GPU s':>6} {'RTF':>5}")
    for r in rs:
        l = r.get("latency", {})
        w = wer(ref["text"], r["text"]) * 100 if ref else float("nan")
        comp = r.get("compute", 0)
        print(f"{r['name']:26} {len(norm_words(r['text'])):5d} {w:7.1f}% | "
              f"{l.get('mean', float('nan')):8.2f} {l.get('p50', float('nan')):5.2f} {l.get('p90', float('nan')):5.2f} "
              f"{l.get('max', float('nan')):5.2f} | {comp:6.1f} {comp / r['audio_sec']:5.2f}")


def cmd_resample(a):
    """Synthetic checks at the device's rate: an out-of-band tone must vanish (else it aliases into speech
    band), an in-band tone must stay clean (no chunk-boundary glitches)."""
    rate = load_wav(os.path.join(HERE, "sample.wav"))[1]
    t = np.arange(rate * 2) / rate
    tone = lambda f: np.stack([0.5 * np.sin(2 * np.pi * f * t)] * 2, 1).astype(np.float32)
    for m in ("soxr", "legacy"):
        y12 = resample(tone(12000), rate, m)[2000:-2000]
        y1 = resample(tone(1000), rate, m)[2000:-2000]
        n = np.arange(len(y1)) / SR
        A = np.stack([np.sin(2 * np.pi * 1000 * n), np.cos(2 * np.pi * 1000 * n)], 1)
        fit = A @ np.linalg.lstsq(A, y1, rcond=None)[0]
        snr = 10 * np.log10(np.mean(fit ** 2) / np.mean((y1 - fit) ** 2))
        print(f"{m:7} 12 kHz tone (should vanish): {20 * np.log10(np.sqrt(np.mean(y12 ** 2)) / 0.3536):6.1f} dB rel. input"
              f" | 1 kHz tone SNR: {snr:5.1f} dB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--mode", default="stream", choices=["stream", "legacy", "offline"])
    r.add_argument("--model", default="large-v3-turbo")
    r.add_argument("--beam", type=int, default=5)
    r.add_argument("--resample", default="soxr", choices=["soxr", "legacy"])
    r.add_argument("--terms", default="none", help="'none', 'cfg' (config.json) or comma-separated list")
    r.add_argument("--pause", type=float, default=0.5)
    r.add_argument("--ctx", type=int, default=40, help="words of previous text passed as prompt")
    r.add_argument("--step", type=float, default=1.0)
    rp = sub.add_parser("report")
    rp.add_argument("--ref", default="ref_offline_large-v3")
    sub.add_parser("resample")
    a = ap.parse_args()
    dict(run=cmd_run, report=cmd_report, resample=cmd_resample)[a.cmd](a)
