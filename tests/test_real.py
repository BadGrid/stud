"""Question understanding on a REAL recorded pair (tests/lectures/zoom_math.wav), against hand labels (real_labels.py).
  python tests/test_real.py --mode ref      # utterances = offline large-v3 transcript (isolates the understander)
  python tests/test_real.py --mode stream   # utterances from the live streaming engine (whole pipeline)
  --me NAME  # who 'I' am for this run (default: first name in config.json "me")"""
import argparse
import contextlib
import io
import json
import os
import re
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np

import llm
import listen
from real_labels import AMBIGUOUS, QUESTIONS
from understand import Understander

ap = argparse.ArgumentParser()
ap.add_argument("--mode", default="ref", choices=["ref", "stream"])
ap.add_argument("--me", default=None)
ap.add_argument("--wav", default=os.path.join(HERE, "lectures", "zoom_math.wav"))
ap.add_argument("--tag", default="")
a = ap.parse_args()
cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
me = [a.me] if a.me else cfg["me"]
llm.ensure_server(os.path.join(ROOT, cfg["llm_model"]))

utts = []
if a.mode == "ref":
    rows = []
    for l in open(os.path.join(HERE, "lectures", "zoom_math.ref.txt"), encoding="utf-8"):
        m = re.match(r"\[(\d+):(\d+)\] (.*)", l)
        if m:
            rows.append((int(m[1]) * 60 + int(m[2]), m[3].strip()))
    for i, (t0, tx) in enumerate(rows):
        nxt = rows[i + 1][0] if i + 1 < len(rows) else t0 + 5
        utts.append((t0, min(nxt, t0 + max(1.0, len(tx) / 14)), tx))
else:
    from stream import SR, Streamer, load_model
    w = wave.open(a.wav)
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    model = load_model(cfg["model"])
    st = Streamer(model, lang=cfg["language"], terms=cfg.get("terms", []), beam=cfg["beam_size"])
    con = listen.Console(on_utterance=lambda t0, t1, tx: utts.append((t0, t1, tx)))
    import time
    x = np.concatenate([x, np.zeros(int(2.5 * SR), np.float32)])
    virt, fed = 0.0, 0
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        while virt < len(x) / SR:
            tgt = int(virt * SR)
            if tgt > fed:
                st.feed(x[fed:tgt]); fed = tgt
            t = time.perf_counter()
            ev = st.step()
            virt += max(time.perf_counter() - t, 0.1)
            if ev:
                con.on_events(ev, virt)
        con.close(); con.flush_utterance()
    print(f"расшифровка: {len(utts)} реплик", flush=True)

und = Understander(me)
fired = []
for t0, t1, tx in utts:
    fired += und.add_line(t0, t1, tx)
fired += und.tick(1e9)


def fmt(t):
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


used, rows_out = set(), []
hit = wrong = 0
for qt, who in QUESTIONS:
    exp = "me" if who.startswith("other:") and any(n.lower()[:-1] in who.lower() for n in me) else who.split(":")[0]
    cand = [i for i, f in enumerate(fired) if i not in used and qt - 3 <= f["t"] <= qt + 16]
    if not cand:
        rows_out.append((fmt(qt), who, exp, "ПРОПУЩЕН", "")); continue
    i = cand[0]; used.add(i); f = fired[i]
    ok = f["addressee_type"] == exp
    hit += ok; wrong += (not ok)
    rows_out.append((fmt(qt), who, exp, "ok" if ok else f"не тот адресат ({f['addressee_type']})", f["question"]))
extra = [f for i, f in enumerate(fired) if i not in used]
fp, amb, dup = [], [], []
for f in extra:
    if any(lo <= f["t"] <= hi + 4 for lo, hi in AMBIGUOUS):
        amb.append(f)
    elif any(qt - 3 <= f["t"] <= qt + 30 for qt, _ in QUESTIONS):
        dup.append(f)
    else:
        fp.append(f)
out = [f"| время | кому (разметка) | ждём | итог | что показано |", "|---|---|---|---|---|"]
out += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} |" for r in rows_out]
out.append("")
out.append(f"**Ложные срабатывания: {len(fp)}**")
out += [f"- {fmt(f['t'])} ({f['addressee_type']} {f['addressee_name']}): {f['question']}" for f in fp]
out.append(f"\nДубли рядом с настоящими вопросами: {len(dup)}; в сомнительных местах (препод сам отвечает, перекличка): {len(amb)}")
out += [f"- {fmt(f['t'])} ({f['addressee_type']}): {f['question']}" for f in dup + amb]
lt = sorted(und.llm_times)
out.append(f"\nВопросов размечено {len(QUESTIONS)}: найдено с верным адресатом {hit}, найдено с неверным {wrong}, "
           f"пропущено {len(QUESTIONS) - hit - wrong}. Реплик {len(utts)}, вызовов LLM {len(lt)}, ср. {sum(lt) / len(lt):.2f} с. "
           f"Режим {a.mode}, я = {me[0]}.")
txt = "\n".join(out)
print(txt)
open(os.path.join(HERE, "out", f"real_{a.mode}_{me[0]}{a.tag}.md"), "w", encoding="utf-8").write(txt + "\n")
