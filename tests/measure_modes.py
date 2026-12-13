"""fast / balance / smart on the real labelled pair (tests/lectures/zoom_math.wav, labels in real_labels.py).

  python tests/measure_modes.py MODE                          # whole pair, virtual clock (faster than real time)
  python tests/measure_modes.py MODE --realtime --from 9:00 --to 17:00    # wall clock, ASR and LLM share the GPU
  python tests/measure_modes.py MODE --asr large-v3 --llm models/x.gguf   # try another combination
  python tests/measure_modes.py --report                      # table of everything measured

Hint latency = moment the hint would appear minus the moment the question stopped sounding.
VRAM = peak of nvidia-smi during the run minus what was used before anything of ours was loaded.
"""
import argparse
import contextlib
import glob
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "out")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")

from real_labels import AMBIGUOUS, QUESTIONS, t as sec

ap = argparse.ArgumentParser()
ap.add_argument("mode", nargs="?", choices=["fast", "balance", "smart"])
ap.add_argument("--realtime", action="store_true")
ap.add_argument("--from", dest="t_from", default="0:00")
ap.add_argument("--to", dest="t_to", default="59:00")
ap.add_argument("--asr")
ap.add_argument("--llm")
ap.add_argument("--beam", type=int)
ap.add_argument("--me", default="Жора")  # this pair has a student with that name: exercises the "ВАМ" path
ap.add_argument("--report", action="store_true")
a = ap.parse_args()


def report():
    print("| режим | ASR | LLM | прогон | найдено | не тот адресат | пропущено | ложных | задержка, с (медиана / макс) "
          "| слово в тексте, с | VRAM, ГБ |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    order = {"fast": 0, "balance": 1, "smart": 2}
    rows = [json.load(open(f, encoding="utf-8")) for f in glob.glob(os.path.join(OUT, "mode_*.json"))]
    for r in sorted(rows, key=lambda r: (r["realtime"], order[r["mode"]], r["asr"], r["llm"])):
        kind = f"реальное время {r['span']}" if r["realtime"] else "вся пара"
        print(f"| {r['mode']} | {r['asr']} b{r['beam']} | {r['llm']} | {kind} | {r['hit']}/{r['labelled']} | {r['wrong']} "
              f"| {r['missed']} | {r['fp']} | {r['lat_med']:.1f} / {r['lat_max']:.1f} | {r['word_med']:.1f} "
              f"| {r['vram']:.1f} |")


if a.report or not a.mode:
    report()
    sys.exit()


def vram() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, creationflags=0x08000000).stdout
    return int(out.split()[0])


base_vram, peak = vram(), [0]
stop_sampling = threading.Event()


def sample():
    while not stop_sampling.wait(0.5):
        peak[0] = max(peak[0], vram())


threading.Thread(target=sample, daemon=True).start()

import numpy as np

import llm
import listen
from modes import load_modes
from stream import SR, Streamer, load_model
from understand import Understander

cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
m = load_modes(cfg)[a.mode]
asr, beam, llm_path = a.asr or m["asr"], a.beam or m["beam"], a.llm or m["llm"]

lo, hi = sec(a.t_from), sec(a.t_to)
w = wave.open(os.path.join(HERE, "lectures", "zoom_math.wav"))
audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
audio = np.concatenate([audio[int(lo * SR):int(hi * SR)], np.zeros(int(2.5 * SR), np.float32)])

llm.ensure_server(os.path.join(ROOT, llm_path))
model = load_model(asr)
st = Streamer(model, lang=cfg["language"], terms=cfg.get("terms", []), beam=beam)
und = Understander([a.me])
utts: "queue.Queue" = queue.Queue()
con = listen.Console(on_utterance=lambda t0, t1, tx: utts.put((t0, t1, tx)))
fired, lat, word = [], [], []
feed_console = con.on_events


def on_events(events, now):
    word.extend(now - w[1] for kind, words, *_ in events if kind == "final" for w in words)
    feed_console(events, now)


con.on_events = on_events


def shown(events, now):
    """now: the moment (audio time) the hint reaches the window."""
    for f in events:
        fired.append(dict(f, t=f["t"] + lo))
        lat.append(now - (f["t"] - und.hold))


quiet = contextlib.redirect_stdout(io.StringIO())
quiet.__enter__()
if a.realtime:
    done = threading.Event()
    start = time.perf_counter()

    def clock():
        return time.perf_counter() - start

    def worker():
        while not (done.is_set() and utts.empty()):
            try:
                t0, t1, tx = utts.get(timeout=0.1)
            except queue.Empty:
                for f in und.tick(clock()):
                    shown([f], clock())
                continue
            for f in und.add_line(t0, t1, tx):
                shown([f], clock())
        time.sleep(und.hold)
        for f in und.tick(1e9):
            shown([f], clock())

    th = threading.Thread(target=worker)
    th.start()
    fed = 0
    while fed < len(audio):
        tgt = min(len(audio), int(clock() * SR))
        if tgt - fed >= 800 or (tgt == len(audio) and tgt > fed):  # the last short piece too
            st.feed(audio[fed:tgt])
            fed = tgt
        ev = st.step()
        if ev:
            con.on_events(ev, clock())
        time.sleep(0.01)
    con.close()
    con.flush_utterance()
    done.set()
    th.join()
else:
    virt, fed, free = 0.0, 0, 0.0  # free: when the LLM thread gets idle
    while virt < len(audio) / SR:
        tgt = int(virt * SR)
        if tgt > fed:
            st.feed(audio[fed:tgt])
            fed = tgt
        t = time.perf_counter()
        ev = st.step()
        virt += max(time.perf_counter() - t, 0.1)
        if ev:
            con.on_events(ev, virt)
        while not utts.empty():
            t0, t1, tx = utts.get()
            for f in und.tick(t0):
                shown([f], max(free, f["t"]))
            free = max(free, virt)
            t = time.perf_counter()
            und.add_line(t0, t1, tx)
            free += time.perf_counter() - t
        for f in und.tick(virt):
            shown([f], max(free, f["t"]))
    con.close()
    con.flush_utterance()
    for f in und.tick(1e9):
        shown([f], max(free, f["t"]))
quiet.__exit__(None, None, None)
stop_sampling.set()

labels = [(qt, who) for qt, who in QUESTIONS if lo <= qt < hi]
used, hit, wrong, misses = set(), 0, 0, []
for qt, who in labels:
    exp = "me" if who.startswith("other:") and a.me.lower()[:-1] in who.lower() else who.split(":")[0]
    cand = [i for i, f in enumerate(fired) if i not in used and qt - 3 <= f["t"] <= qt + 16]
    if not cand:
        misses.append(f"{int(qt // 60):02d}:{int(qt % 60):02d}")
        continue
    used.add(cand[0])
    ok = fired[cand[0]]["addressee_type"] == exp
    hit += ok
    wrong += not ok
fp = [f for i, f in enumerate(fired) if i not in used
      and not any(x <= f["t"] <= y + 4 for x, y in AMBIGUOUS)
      and not any(qt - 3 <= f["t"] <= qt + 30 for qt, _ in labels)]
word = sorted(word) or [0]
res = dict(mode=a.mode, asr=asr, beam=beam, llm=os.path.basename(llm_path).replace("-Q4_K_M.gguf", ""),
           realtime=a.realtime, span=f"{a.t_from}–{a.t_to}", labelled=len(labels), hit=hit, wrong=wrong,
           missed=len(labels) - hit - wrong, fp=len(fp), lat_med=float(np.median(lat or [0])),
           lat_max=float(max(lat or [0])), word_med=float(word[len(word) // 2]),
           vram=(peak[0] - base_vram) / 1024, missed_at=misses,
           fp_list=[f"{f['t']:.0f}s {f['question']}" for f in fp])
os.makedirs(OUT, exist_ok=True)
name = f"mode_{'rt' if a.realtime else 'full'}_{a.mode}_{asr}_{res['llm']}.json"
json.dump(res, open(os.path.join(OUT, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps({k: v for k, v in res.items() if k != "fp_list"}, ensure_ascii=False), flush=True)
