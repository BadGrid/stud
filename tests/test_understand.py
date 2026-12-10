"""Question-understanding test: replays the fake pair (tests/transcripts.py) through Understander with a virtual clock.

  python tests/test_understand.py [--model PATH] [--plain]   # --plain strips punctuation/case (worst-case ASR)
Prints a table with what was expected vs. what fired; writes tests/out/understand*.md
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")

import json
import llm
import importlib
from understand import Understander

ap = argparse.ArgumentParser()
ap.add_argument("--model", default=os.path.join(ROOT, "models", "Qwen3-8B-Q4_K_M.gguf"))
ap.add_argument("--plain", action="store_true")
ap.add_argument("--tag", default="")
ap.add_argument("--set", default="transcripts")
ap.add_argument("-v", action="store_true")
ap.add_argument("--hold", type=float, default=1.5)
a = ap.parse_args()
SCENES = importlib.import_module(a.set).SCENES
cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))

llm.ensure_server(a.model)


def plain(s):
    return re.sub(r"[^\w\s]", "", s.lower())


rows, t_scene = [], 0.0
u = Understander(cfg["me"], hold=a.hold)
fired_all = []
for sc in SCENES:
    t, start, fired = t_scene, t_scene, []
    u.pending = None
    for gap, text in sc["lines"]:
        t += gap
        text = plain(text) if a.plain else text
        t1 = t + len(text) / 14
        fired += u.add_line(t, t1, text)
        t = t1
    fired += u.tick(t + 10)
    t_scene = t + 40
    got = [f for f in fired]
    exp = sc["expect"]
    if exp == "none":
        ok = not got
        res = "—" if not got else f"{got[0]['addressee_type']}: {got[0]['question']}"
    else:
        ok = len(got) == 1 and got[0]["addressee_type"] == exp
        res = "ничего" if not got else "; ".join(f"{g['addressee_type']}({g['addressee_name']}): {g['question']}" for g in got)
    ans = got[0]["answer"] if got else ""
    ans_ok = None
    if sc.get("answer_has") and got:
        ans_ok = any(k in ans.lower() for k in sc["answer_has"])
    if a.v and not ok:
        for tx, r in u.trace[-len(sc['lines']):]:
            print('   TRACE', sc['id'], '|', tx[:50], '|', {k: v for k, v in r.items() if k != 'answer'})
    rows.append((sc["id"], sc["kind"], exp, ok, res, ans, ans_ok))

n_ok = sum(r[3] for r in rows)
lines = [f"| сцена | что проверяем | ожидалось | итог | что сработало | ответ |", "|---|---|---|---|---|---|"]
for id_, kind, exp, ok, res, ans, ans_ok in rows:
    mark = "OK" if ok else "**ОШИБКА**"
    if ok and ans_ok is False:
        mark = "ok, ответ мимо"
    lines.append(f"| {id_} | {kind} | {exp} | {mark} | {res} | {ans} |")
fp = sum(1 for r in rows if r[2] == "none" and not r[3])
fn = sum(1 for r in rows if r[2] != "none" and not r[3] and r[4] == "ничего")
wrong = sum(1 for r in rows if r[2] != "none" and not r[3] and r[4] != "ничего")
lt = sorted(u.llm_times)
summary = (f"\nВерно {n_ok}/{len(rows)}; ложных срабатываний {fp}; пропусков {fn}; не тот адресат/дубль {wrong}. "
           f"LLM на реплику: ср. {sum(lt) / len(lt):.2f} с, p90 {lt[int(len(lt) * .9)]:.2f} с, макс {lt[-1]:.2f} с "
           f"({'без пунктуации' if a.plain else 'с пунктуацией'}, модель {os.path.basename(a.model)})")
out = "\n".join(lines) + "\n" + summary
print(out)
os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
name = "understand_" + a.set.replace("transcripts_", "").replace("transcripts", "main") + ("_plain" if a.plain else "") + (("_" + a.tag) if a.tag else "") + ".md"
open(os.path.join(HERE, "out", name), "w", encoding="utf-8").write(out + "\n")
