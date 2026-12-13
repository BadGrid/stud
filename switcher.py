"""Runtime fast / balance / smart switching: swaps the ASR model and the LLM server while audio keeps arriving.

The audio loop takes `asr_lock` around transcription (and simply skips it while the lock is busy: audio piles
up in the buffer and is transcribed afterwards); the LLM thread takes `llm_lock` around its calls.
"""
import gc
import os
import threading

import llm

HERE = os.path.dirname(os.path.abspath(__file__))
TITLES = {"fast": "быстро", "balance": "баланс", "smart": "умно"}


class Switcher:
    def __init__(self, modes, mode, streamer, load_model, und, on_status):
        """on_status(text, busy): called from the switching thread."""
        self.modes, self.st, self.load_model, self.on_status = modes, streamer, load_model, on_status
        self.und = und  # None when there is no LLM
        self.asr, self.llm = modes[mode]["asr"], modes[mode]["llm"] if und else None
        self.asr_lock, self.llm_lock = threading.Lock(), threading.Lock()
        self.wanted = mode
        self.request = threading.Event()
        self.stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def switch(self, mode: str):
        self.wanted = mode
        self.request.set()

    def _run(self):
        while not self.stop.is_set():
            if self.request.wait(0.2):
                self.request.clear()
                self.apply(self.wanted)

    def apply(self, mode: str):
        want = self.modes[mode]
        new_llm = want["llm"] if self.und else None
        swap_asr, swap_llm = want["asr"] != self.asr, new_llm != self.llm
        if not swap_asr and not swap_llm:
            self._settings(mode)
            return
        self.on_status(f"Переключаю на «{TITLES[mode]}», звук не теряется…", True)
        try:
            with self.llm_lock:
                if swap_llm:
                    llm.stop_server()  # free its memory first: both big models do not fit side by side
                if swap_asr:
                    with self.asr_lock:
                        self._load_asr(want["asr"])
                if swap_llm:
                    llm.ensure_server(os.path.join(HERE, new_llm))
                    self.llm = new_llm
            self._settings(mode)
        except Exception as e:  # out of memory, missing file...: stay usable on what we had
            print(f"Не удалось переключить режим: {e}", flush=True)
            with self.llm_lock, self.asr_lock:
                if self.st.model is None:
                    self._load_asr(self.asr)
                if self.llm:
                    llm.ensure_server(os.path.join(HERE, self.llm))
            self.on_status(f"Не получилось включить «{TITLES[mode]}»: {e}", False)

    def _settings(self, mode: str):
        """The cheap part of a mode, applied once the models are in place."""
        self.st.beam = self.modes[mode]["beam"]
        print(f"Режим: {mode} ({self.asr}, {os.path.basename(self.llm or '-')})", flush=True)
        self.on_status(f"Режим «{TITLES[mode]}» включён.", False)

    def _load_asr(self, name: str):
        self.st.model = None
        gc.collect()
        self.st.model = self.load_model(name)
        self.asr = name
