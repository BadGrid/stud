"""Local LLM via llama.cpp's llama-server (portable binary in C:\\stud\\llama, no install, no admin)."""
import atexit
import json
import os
import subprocess
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_EXE = os.path.join(HERE, "llama", "llama-server.exe")
PORT = 8081
BASE = f"http://127.0.0.1:{PORT}"
_proc = None


def server_up() -> bool:
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_server(model_path: str, ctx: int = 8192, wait: float = 180.0):
    """Start llama-server on a fixed local port unless one is already answering there."""
    global _proc
    if server_up():
        return
    log = open(os.path.join(HERE, "llama", "server.log"), "wb")
    _proc = subprocess.Popen(
        [SERVER_EXE, "-m", model_path, "--host", "127.0.0.1", "--port", str(PORT),
         "-ngl", "99", "-c", str(ctx), "--jinja", "-fa", "on", "--parallel", "1"],
        stdout=log, stderr=log, creationflags=0x08000000,  # CREATE_NO_WINDOW
    )
    atexit.register(stop_server)
    t0 = time.time()
    while time.time() - t0 < wait:
        if _proc.poll() is not None:
            raise RuntimeError("llama-server exited, see llama/server.log")
        if server_up():
            return
        time.sleep(0.5)
    raise RuntimeError("llama-server did not become ready")


def stop_server():
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
        try:
            _proc.wait(5)
        except Exception:
            _proc.kill()
    _proc = None


def chat_json(system: str, user: str, schema: dict, max_tokens: int = 220) -> dict:
    body = {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "max_tokens": max_tokens,
        "cache_prompt": True,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "r", "strict": True, "schema": schema}},
    }
    req = urllib.request.Request(BASE + "/v1/chat/completions", json.dumps(body).encode("utf-8"),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.load(r)
    ch = out["choices"][0]
    try:
        return json.loads(ch["message"]["content"])
    except json.JSONDecodeError:
        if ch.get("finish_reason") == "length" and max_tokens < 800:  # truncated: retry with more room
            return chat_json(system, user, schema, max_tokens * 2)
        raise
