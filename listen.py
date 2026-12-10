"""Listen to system audio output (WASAPI loopback), stream-transcribe on GPU.
Final text is printed in white; the not-yet-settled tail is shown in gray and gets replaced."""
import argparse
import json
import os
import queue
import shutil
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
os.system("")  # enable ANSI on Windows console

import numpy as np
import pyaudiowpatch as pyaudio
import soxr

from stream import SR, Streamer, load_model

HERE = os.path.dirname(os.path.abspath(__file__))
GRAY, RESET = "\x1b[90m", "\x1b[0m"


def fmt(t: float) -> str:
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}"


class Console:
    """One live line: finalized text + gray draft. Closed into a permanent line on sentence end / pause."""

    def __init__(self):
        self.final, self.draft, self.t, self.lat = "", "", 0.0, []

    def render(self, closing=False):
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
        if self.final:
            self.render(closing=True)
            if self.lat:
                sys.stdout.write(f"{GRAY}  ({sum(self.lat) / len(self.lat):.1f} с){RESET}")
            sys.stdout.write("\n")
        self.final, self.draft, self.lat = "", "", []

    def on_events(self, events, now):
        for kind, words, *rest in events:
            if kind == "final":
                for w in words:
                    if not self.final:
                        self.t = w[0]
                    self.final += ("" if not self.final else " ") + w[2]
                    self.lat.append(now - w[1])
                    if (len(self.final) >= 50 and w[2][-1:] in ".?!") or len(self.final) >= 95:
                        self.close()
                if rest and rest[0]:  # paused
                    self.close()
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

    p = pyaudio.PyAudio()
    dev = p.get_default_wasapi_loopback()
    rate, ch = int(dev["defaultSampleRate"]), int(dev["maxInputChannels"])
    print(f"Устройство: {dev['name']} | {rate} Hz, {ch} ch", flush=True)
    t0 = time.time()
    print(f"Загрузка модели {args.model} (cuda, float16)...", flush=True)
    model = load_model(args.model)
    print(f"Готово за {time.time() - t0:.1f} с. Слушаю. Ctrl+C — стоп.\n", flush=True)

    st = Streamer(model, lang=args.lang, terms=cfg.get("terms", []), beam=args.beam)
    rs = soxr.ResampleStream(rate, SR, 1, dtype="float32", quality="HQ")
    q: "queue.Queue[bytes]" = queue.Queue()
    stream = p.open(format=pyaudio.paFloat32, channels=ch, rate=rate, input=True,
                    input_device_index=dev["index"], frames_per_buffer=int(rate * 0.05),
                    stream_callback=lambda d, *_: (q.put(d) or (None, pyaudio.paContinue)))
    start, fed = time.time(), 0
    con = Console()
    try:
        while True:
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
    except KeyboardInterrupt:
        con.close()
        print("Стоп.")
    finally:
        stream.stop_stream()
        stream.close()
        p.terminate()


if __name__ == "__main__":
    main()
