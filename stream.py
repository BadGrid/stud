"""Streaming ASR engine: growing buffer + LocalAgreement-2 + Silero VAD pause finalization.

Audio is fed as 16 kHz mono float32. step() re-transcribes the buffer (with word timestamps), commits the
prefix that two consecutive passes agree on, and on a VAD-detected pause commits everything. Committed text
is final and never changes; the uncommitted tail is a draft. The buffer is only ever cut at a word boundary,
at the quietest spot there.
"""
import os
import re
import importlib.util

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HOME", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".hf"))

# CUDA libs come from pip wheels (no system install, no admin)
for _pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_nvrtc"):
    _spec = importlib.util.find_spec(_pkg)
    if _spec and _spec.submodule_search_locations:
        _bin = os.path.join(list(_spec.submodule_search_locations)[0], "bin")
        if os.path.isdir(_bin):
            os.add_dll_directory(_bin)
            os.environ["PATH"] = _bin + os.pathsep + os.environ["PATH"]

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.vad import get_vad_model

SR = 16000
VAD_N = 512  # silero frame, 32 ms


def norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower().replace("ё", "е"))


PHANTOMS = [p.split() for p in (
    "продолжение следует", "спасибо за просмотр", "субтитры сделал dimatorzok", "субтитры делал dimatorzok",
    "субтитры создавал dimatorzok", "редактор субтитров а семкин", "корректор а егорова",
    "подписывайтесь на канал", "thanks for watching", "dimatorzok",
)]


def strip_phantoms(words):
    """Drop Whisper's stock hallucinations ('Продолжение следует', DimaTorzok...) from either end of a hypothesis."""
    again = True
    while again and words:
        again = False
        toks = [norm(w[2]) for w in words]
        for ph in PHANTOMS:
            n = len(ph)
            if toks[-n:] == ph:
                words, again = words[:-n], True
                break
            if toks[:n] == ph:
                words, again = words[n:], True
                break
    return words


def collapse_loops(words, max_run=8):
    """Whisper can get stuck repeating one token (laughter, music). Keep at most max_run in a row."""
    out, run = [], 0
    for w in words:
        run = run + 1 if out and norm(out[-1][2]) == norm(w[2]) else 1
        if run <= max_run:
            out.append(w)
    return out


def load_model(name: str) -> WhisperModel:
    m = WhisperModel(name, device="cuda", compute_type="float16")
    list(m.transcribe(np.zeros(SR, dtype=np.float32), language="en")[0])  # warm-up
    return m


class Streamer:
    def __init__(self, model, lang="ru", terms=(), beam=5, step=1.0, pause=0.5,
                 trim_at=8.0, max_buf=22.0, prompt_words=40, vad_thr=0.5):
        self.model, self.lang, self.terms, self.beam = model, (None if lang == "auto" else lang), list(terms), beam
        self.step_sec, self.pause, self.trim_at, self.max_buf = step, pause, trim_at, max_buf
        self.prompt_words, self.vad_thr = prompt_words, vad_thr
        self.vad = get_vad_model()
        self.buf = np.zeros(0, np.float32)
        self.t0 = 0.0                 # absolute time of buf[0]
        self.vad_raw = np.zeros(0, np.float32)
        self.vad_t = 0.0              # absolute time up to which VAD has run
        self.last_speech_t = None     # abs end time of the latest speech frame
        self.fin_t = -1.0             # speech up to here has been finalized by a pause
        self.committed = []           # (start, end, text), final
        self.commit_t = 0.0
        self.prev = []                # previous hypothesis (uncommitted words)
        self.last_tx_end = -1e9       # audio end time of the last transcription pass
        self.stats = dict(passes=0, pause_final=0, trims=0, forced=0, compute=0.0)

    # ---- input -----------------------------------------------------------------------------------
    def feed(self, x: np.ndarray):
        self.buf = np.concatenate([self.buf, x.astype(np.float32, copy=False)])
        self.vad_raw = np.concatenate([self.vad_raw, x.astype(np.float32, copy=False)])
        n = len(self.vad_raw) // VAD_N * VAD_N
        if n:
            probs = np.asarray(self.vad(self.vad_raw[:n].copy())).reshape(-1)
            for p in probs:
                self.vad_t += VAD_N / SR
                if p > self.vad_thr:
                    self.last_speech_t = self.vad_t
            self.vad_raw = self.vad_raw[n:]

    @property
    def end_t(self) -> float:
        return self.t0 + len(self.buf) / SR

    # ---- helpers ---------------------------------------------------------------------------------
    def _trim_to(self, t: float):
        t = min(max(t, self.t0), self.end_t)
        self.buf = self.buf[int(round((t - self.t0) * SR)):]
        self.t0 = t

    def _quiet_point(self, lo: float, hi: float) -> float:
        """Quietest 20 ms spot in [lo, hi] (abs times); used so a cut never lands inside a word."""
        lo, hi = max(lo, self.t0), min(hi, self.end_t)
        if hi - lo < 0.04:
            return max(lo, min(hi, (lo + hi) / 2))
        a, b = int((lo - self.t0) * SR), int((hi - self.t0) * SR)
        seg, h = self.buf[a:b], int(0.02 * SR)
        k = (len(seg) - h) // (h // 2) + 1
        if k < 1:
            return (lo + hi) / 2
        e = [np.sqrt(np.mean(seg[i * (h // 2): i * (h // 2) + h] ** 2)) for i in range(k)]
        i = int(np.argmin(e))
        return lo + (i * (h // 2) + h / 2) / SR

    def _prompt(self) -> str:
        ctx = [w[2] for w in self.committed if w[1] <= self.t0 + 0.05][-self.prompt_words:]
        head = (", ".join(self.terms) + ". ") if self.terms else ""
        return (head + " ".join(ctx)).strip()

    def _transcribe(self):
        t = __import__("time").perf_counter()
        segs, _ = self.model.transcribe(
            self.buf, language=self.lang, beam_size=self.beam, word_timestamps=True,
            condition_on_previous_text=False, initial_prompt=self._prompt() or None,
            vad_filter=True, no_speech_threshold=0.6,
        )
        words = [(self.t0 + w.start, self.t0 + w.end, w.word.strip())
                 for s in segs for w in (s.words or []) if w.word.strip()]
        self.stats["compute"] += __import__("time").perf_counter() - t
        self.stats["passes"] += 1
        return words

    # ---- main step -------------------------------------------------------------------------------
    def step(self):
        """Returns list of events: ('final', words, paused) / ('draft', words)."""
        ev, end_t = [], self.end_t
        if self.last_speech_t is None or self.last_speech_t <= self.fin_t + 1e-6 \
                or self.last_speech_t <= self.commit_t - 0.3:
            # no new speech: drop audio, keep a short tail
            if len(self.buf) / SR > 1.0:
                self._trim_to(end_t - 0.5)
            self.prev = []
            return ev
        pausing = end_t - self.last_speech_t >= self.pause
        if not pausing and end_t - self.last_tx_end < self.step_sec:
            return ev

        hyp = self._transcribe()
        self.last_tx_end = end_t
        # drop words already committed (time overlap) and n-gram repeats at the seam
        hyp = [w for w in hyp if w[0] >= self.commit_t - 0.1]
        for n in range(min(5, len(hyp), len(self.committed)), 0, -1):
            if [norm(w[2]) for w in self.committed[-n:]] == [norm(w[2]) for w in hyp[:n]]:
                hyp = hyp[n:]
                break

        # Whisper's well-known phantom phrases on noise/music (YouTube subtitle artifacts)
        hyp = strip_phantoms(hyp)
        hyp = collapse_loops(hyp)

        if pausing:
            n_commit = len(hyp)
        else:
            n_commit = 0
            while n_commit < min(len(self.prev), len(hyp)) and \
                    norm(self.prev[n_commit][2]) == norm(hyp[n_commit][2]):
                n_commit += 1
            if len(self.buf) / SR > self.max_buf:  # nothing settles for too long: force
                forced = sum(1 for w in hyp if w[1] <= end_t - 4.0)
                if forced > n_commit:
                    n_commit = forced
                    self.stats["forced"] += 1

        if n_commit:
            words = hyp[:n_commit]
            self.committed += words
            self.commit_t = words[-1][1]
            ev.append(("final", words, pausing))
        elif pausing:
            ev.append(("final", [], True))
        rest = hyp[n_commit:]
        self.prev = rest

        if pausing:
            self.fin_t = self.last_speech_t
            self.stats["pause_final"] += 1
            self._trim_to(end_t - 0.3)
            self.prev = []
            ev.append(("draft", []))
        else:
            ev.append(("draft", rest))
            if n_commit and len(self.buf) / SR > self.trim_at:
                nxt = rest[0][0] if rest else self.commit_t + 0.3
                cut = self._quiet_point(self.commit_t - 0.05, min(nxt, self.commit_t + 0.3))
                self._trim_to(cut)
                self.stats["trims"] += 1
        return ev
