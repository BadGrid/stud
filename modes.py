"""What the fast / balance / smart switch actually changes. Chosen by tests/measure_modes.py on a real pair.

config.json: "model", "beam_size", "llm_model" describe balance; an optional "modes" object overrides any field, e.g.
  "modes": {"smart": {"llm": "models/other.gguf"}}
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def load_modes(cfg: dict) -> dict:
    asr, beam, llm = cfg.get("model", "large-v3-turbo"), int(cfg.get("beam_size", 5)), cfg.get("llm_model", "")
    modes = {
        "fast": {"asr": asr, "beam": 1, "llm": llm},
        "balance": {"asr": asr, "beam": beam, "llm": llm},
        "smart": {"asr": "large-v3", "beam": beam, "llm": "models/Qwen3.5-9B-Q4_K_M.gguf"},
    }
    for name, override in cfg.get("modes", {}).items():
        if name in modes:
            modes[name].update(override)
    for m in modes.values():  # a missing bigger model must not break the app
        if m["llm"] and not os.path.exists(os.path.join(HERE, m["llm"])):
            m["llm"] = llm
    return modes
