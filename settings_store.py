"""config.json stays the single source of truth; the settings window only edits it.

Every set() writes the file (atomically) and emits `changed(key, value)` so running code can apply it at once.
"""
import json
import os
import subprocess

from PySide6.QtCore import QObject, Signal

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")

DEFAULTS = {
    "me": ["Андрей"],
    "subject": "",
    "terms": [],
    "audio_device": "",     # "" = system default output
    "mode": "balance",       # fast | balance | smart
    "opacity": 150,          # alpha of the dark tint over the blur, 20..235
    "hotkey": "Ctrl+Alt+S",  # show / hide the window
    "gesture": "flip",       # flip | shake | both: how the settings are opened
}

# keys that need a restart; the settings window says so
RESTART_KEYS = ("model", "language", "llm_model")


class Settings(QObject):
    changed = Signal(str, object)

    def __init__(self, path=CONFIG):
        super().__init__()
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def get(self, key, default=None):
        if key in self.data:
            return self.data[key]
        return DEFAULTS.get(key, default)

    def set(self, key, value):
        if self.data.get(key, DEFAULTS.get(key)) == value:
            return
        self.data[key] = value
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, self.path)
        self.changed.emit(key, value)


_info = None


def build_info() -> tuple[str, str]:
    """(short commit hash, commit date): shown on the 'serial number' sticker."""
    global _info
    if _info is None:
        try:
            out = subprocess.run(["git", "log", "-1", "--format=%h|%cs"], cwd=HERE, capture_output=True,
                                 text=True, timeout=3, creationflags=0x08000000).stdout.strip()
            h, d = out.split("|")
            _info = (h, d)
        except Exception:
            _info = ("dev", "0000-00-00")
    return _info
