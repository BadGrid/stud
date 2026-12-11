"""Listen to system audio output (WASAPI loopback), stream-transcribe on GPU.
Final text is printed in white; the not-yet-settled tail is shown in gray and gets replaced."""
import argparse
import json
import os
import queue
import shutil
import signal
import sys
import threading
import time

sys.stdout.reconfigure(encoding="utf-8")
os.system("")  # enable ANSI on Windows console

import numpy as np
import pyaudiowpatch as pyaudio
import soxr

import llm
from stream import SR, Streamer, load_model
from understand import Understander
from window import HintWindow
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

HERE = os.path.dirname(os.path.abspath(__file__))
GRAY, RESET = "\x1b[90m", "\x1b[0m"
LOCK = threading.Lock()  # the console is written from the audio loop and from the LLM thread
STYLE = {"me": "\x1b[1;97;41m", "all": "\x1b[1;30;103m", "other": "\x1b[1;30;47m"}
WHO = {"me": "ВАМ, {name}", "all": "ВСЕМ", "other": "{name}"}


def fmt(t: float) -> str:
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}"


class Console:
    """One live line: finalized text + gray draft. Closed into a permanent line on sentence end / pause."""

    def __init__(self, on_utterance=None):
        self.final, self.draft, self.t, self.lat = "", "", 0.0, []
        self.on_utterance = on_utterance
        self.utt, self.utt_t0, self.utt_t1 = [], 0.0, 0.0  # words of the current utterance for the understander

    def flush_utterance(self):
        if self.utt and self.on_utterance:
            self.on_utterance(self.utt_t0, self.utt_t1, " ".join(self.utt))
        self.utt = []

    def show_question(self, ev):
        who = WHO[ev["addressee_type"]].format(name=ev["addressee_name"])
        with LOCK:
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.write(f"{STYLE[ev['addressee_type']]} ВОПРОС ({who}): {ev['question']} {RESET}\n")
            sys.stdout.write(f"{STYLE[ev['addressee_type']]} ОТВЕТ: {ev['answer']} {RESET}\n")
            self._render(False)

    def render(self, closing=False):
        with LOCK:
            self._render(closing)

    def _render(self, closing=False):
        if not self.final and not self.draft:
            sys.stdout.write("\r\x1b[2K")
            sys.stdout.flush()
            return
        cols = shutil.get_terminal_size((120, 30)).columns - 1
        head = f"[{fmt(self.t)}] "
        fin = (self.final)[: max(0, cols - len(head))]
        dr = "" if closing else (" " + self.draft if self.draft else "")
        dr = dr[: max(0, cols - len(head) - len(fin))]
        sys.stdout.write("\r\x1b[2K" + head + fin + GRAY + dr + RESET)
        sys.stdout.flush()

    def close(self):
        with LOCK:
            if self.final:
                self._render(closing=True)
                if self.lat:
                    sys.stdout.write(f"{GRAY}  ({sum(self.lat) / len(self.lat):.1f} с){RESET}")
                sys.stdout.write("\n")
            self.final, self.draft, self.lat = "", "", []

    def _maybe_flush(self):
        text = " ".join(self.utt)
        if text and (text[-1] in ".?!" and len(text) >= 40 or len(text) >= 200):
            self.flush_utterance()

    def on_events(self, events, now):
        for kind, words, *rest in events:
            if kind == "final":
                for w in words:
                    if not self.utt:
                        self.utt_t0 = w[0]
                    self.utt.append(w[2])
                    self.utt_t1 = w[1]
                    if not self.final:
                        self.t = w[0]
                    self.final += ("" if not self.final else " ") + w[2]
                    self.lat.append(now - w[1])
                    if (len(self.final) >= 50 and w[2][-1:] in ".?!") or len(self.final) >= 95:
                        self.close()
                if rest and rest[0]:  # paused
                    self.close()
                    self.flush_utterance()
                else:
                    self._maybe_flush()
            else:
                self.draft = " ".join(w[2] for w in words)
        self.render()


def main():
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=cfg["model"])
    ap.add_argument("--lang", default=cfg["language"], help="language code or 'auto'")
    ap.add_argument("--beam", type=int, default=cfg["beam_size"])
    args = ap.parse_args()

    app = QApplication(sys.argv)
    win = HintWindow()
    win.set_idle("Загрузка…")
    win.show()
    app.processEvents()
    p = pyaudio.PyAudio()
    dev = p.get_default_wasapi_loopback()
    rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
    print(f"Устройство: {dev['name']} | {rate} Hz, {ch} ch", flush=True)
    t0 = time.time()
    print(f"Загрузка модели {args.model} (cuda, float16)...", flush=True)
    model = load_model(args.model)
    print(f"Готово за {time.time() - t0:.1f} с. Слушаю. Ctrl+C — стоп.\n", flush=True)

    st = Streamer(model, lang=args.lang, terms=cfg.get("terms", []), beam=args.beam)
    con = Console()
    lines_q: "queue.Queue" = queue.Queue()
    os.makedirs(os.path.join(HERE, "transcripts"), exist_ok=True)
    log = open(os.path.join(HERE, "transcripts", time.strftime("%Y-%m-%d_%H-%M") + ".txt"), "a", encoding="utf-8")

    def logline(text):
        log.write(text + "\n")
        log.flush()

    def on_question(ev):
        con.show_question(ev)
        win.question.emit(ev)
        logline(f"[{fmt(ev['t'])}] >>> ВОПРОС ({ev['addressee_type']} {ev['addressee_name']}): "
                f"{ev['question']} | ОТВЕТ: {ev['answer']}")

    und = None
    llm_path = os.path.join(HERE, cfg.get("llm_model", ""))
    if cfg.get("llm_model") and os.path.exists(llm_path):
        print("Запуск LLM (llama-server)...", flush=True)
        t1 = time.time()
        llm.ensure_server(llm_path)
        und = Understander(cfg["me"], on_question=on_question)
        print(f"LLM готова за {time.time() - t1:.1f} с.\n", flush=True)
    else:
        print("LLM не найдена (config.json: llm_model) — только расшифровка.\n", flush=True)
    stop = threading.Event()

    def worker():  # LLM calls live here so the audio loop never waits for them
        while not stop.is_set():
            try:
                t0, t1, text = lines_q.get(timeout=0.2)
            except queue.Empty:
                if und:
                    und.tick(time.time() - start)
                continue
            logline(f"[{fmt(t0)}] {text}")
            if und:
                und.add_line(t0, t1, text)

    con.on_utterance = lambda t0, t1, text: lines_q.put((t0, t1, text))
    rs = soxr.ResampleStream(rate, SR, 1, dtype="float32", quality="HQ")
    q: "queue.Queue[bytes]" = queue.Queue()
    stream = p.open(format=pyaudio.paFloat32, channels=ch, rate=rate, input=True,
                    input_device_index=dev["index"], frames_per_buffer=int(rate * 0.05),
                    stream_callback=lambda d, *_: (q.put(d) or (None, pyaudio.paContinue)))
    start, fed = time.time(), 0
    threading.Thread(target=worker, daemon=True).start()
    win.set_idle("Слушаю…")

    def audio_loop():
        nonlocal fed
        while not stop.is_set():
            chunks = []
            try:
                chunks.append(q.get(timeout=0.05))
            except queue.Empty:
                pass
            while not q.empty():
                chunks.append(q.get_nowait())
            got = bool(chunks)
            for raw in chunks:
                x = np.frombuffer(raw, dtype=np.float32).reshape(-1, ch).mean(axis=1)
                y = rs.resample_chunk(x)
                st.feed(y)
                fed += len(y)
            lag = (time.time() - start) - fed / SR
            if not got and lag > 0.3:  # loopback delivers nothing during digital silence
                st.feed(np.zeros(int(lag * SR), np.float32))
                fed += int(lag * SR)
            events = st.step()
            if events:
                con.on_events(events, time.time() - start)

    audio = threading.Thread(target=audio_loop, daemon=True)
    audio.start()
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    tick = QTimer()  # lets Python handle Ctrl+C while Qt runs
    tick.start(200)
    tick.timeout.connect(lambda: None)
    try:
        app.exec()
    finally:
        stop.set()
        audio.join(timeout=3)
        con.close()
        con.flush_utterance()
        print("Стоп.")
        stream.stop_stream()
        stream.close()
        p.terminate()


if __name__ == "__main__":
    main()
