"""Real-time replay of a wav through the live pipeline (Streamer -> Console utterances -> LLM worker thread).
Measures what the virtual-clock bench cannot: Whisper and the LLM sharing the GPU at the same time.
  python tests/e2e_live.py [tests/sample.wav] [--no-llm]"""
import io
import json
import os
import queue
import sys
import threading
import time
import wave
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
import soxr

import listen
import llm
from stream import SR, Streamer, load_model
from understand import Understander

path = next((a for a in sys.argv[1:] if not a.startswith("--")), os.path.join(HERE, "sample.wav"))
use_llm = "--no-llm" not in sys.argv
cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
w = wave.open(path)
rate, ch = w.getframerate(), w.getnchannels()
x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
x = x.reshape(-1, ch).mean(axis=1)
if rate != SR:
    x = soxr.resample(x, rate, SR, quality="HQ")
print(f"{path}: {len(x) / SR:.0f} с, LLM {'вкл' if use_llm else 'выкл'}", flush=True)

model = load_model(cfg["model"])
st = Streamer(model, lang=cfg["language"], terms=cfg.get("terms", []), beam=cfg["beam_size"])
if use_llm:
    llm.ensure_server(os.path.join(ROOT, cfg["llm_model"]))
und = Understander(cfg["me"]) if use_llm else None
q: queue.Queue = queue.Queue()
con = listen.Console(on_utterance=lambda a, b, t: q.put((a, b, t)))
lat, events, stop = [], [], threading.Event()
start = time.time()


def worker():
    while not stop.is_set():
        try:
            t0, t1, text = q.get(timeout=0.2)
        except queue.Empty:
            und and und.tick(time.time() - start)
            continue
        und and und.add_line(t0, t1, text)


threading.Thread(target=worker, daemon=True).start()
CH, fed = int(0.05 * SR), 0
buf = io.StringIO()
with redirect_stdout(buf):
    while fed < len(x) or time.time() - start < len(x) / SR + 8:
        due = min(len(x), int((time.time() - start) * SR))
        while fed < due:
            st.feed(x[fed:min(fed + CH, due)])
            fed = min(fed + CH, due)
        ev = st.step()
        if ev:
            now = time.time() - start
            for kind, words, *_ in ev:
                if kind == "final":
                    lat += [now - wd[1] for wd in words]
            con.on_events(ev, now)
        time.sleep(0.02)
con.close(); con.flush_utterance()
time.sleep(4); stop.set()
if und:
    und.tick(1e9)
la = np.array(lat)
print(f"слов {len(la)}; задержка слов: ср. {la.mean():.2f} с, p90 {np.percentile(la, 90):.2f} с, макс {la.max():.2f} с")
if und:
    lt = sorted(und.llm_times)
    print(f"LLM: вызовов {len(lt)}, ср. {sum(lt) / len(lt):.2f} с, макс {lt[-1]:.2f} с; сработало вопросов: {len(und.emitted)}")
    for t, qn in und.emitted:
        print(f"  [{listen.fmt(t)}] {qn}")
