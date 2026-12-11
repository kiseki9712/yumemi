"""Private, on-demand llama.cpp server for Yumemi's text model."""
import atexit
import http.client
import json
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
MODEL_DIR = ROOT / "本地模型" / "qwen35"
MODEL = "Qwen3.5-9B-Q4_K_M.gguf"
ALIAS = "yumemi-qwen3.5-9b"


class LocalServer:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.port = 0
        self.token = secrets.token_urlsafe(32)

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self.process = None

    def request(self, path, payload=None, timeout=2):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            body = json.dumps(payload).encode() if payload is not None else None
            conn.request("POST" if body else "GET", path, body, {
                "Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise OSError(f"local model HTTP {response.status}")
            return json.load(response)
        finally:
            conn.close()

    def start(self):
        if self.process is not None and self.process.poll() is None:
            return
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.process = subprocess.Popen([
            str(MODEL_DIR / "llama-server.exe"), "-m", MODEL, "--alias", ALIAS,
            "--host", "127.0.0.1", "--port", str(self.port), "--api-key", self.token,
            "-c", "4096", "-np", "1", "--reasoning", "off", "--no-webui",
            "--sleep-idle-seconds", "180", "--no-warmup",
        ], cwd=MODEL_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 65
        while time.monotonic() < deadline and self.process.poll() is None:
            try:
                if any(m["id"] == ALIAS for m in self.request("/v1/models")["data"]):
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.25)
        self.stop()
        raise OSError("Qwen3.5-9B startup failed")

    def complete(self, turns, detailed):
        if not (MODEL_DIR / MODEL).is_file():
            return "本机尚未安装 Qwen3.5-9B 权重，请运行项目里的「下载主模型.ps1」。"
        if not self.lock.acquire(timeout=12):
            return "上一条回答还在生成，过一会儿再问我吧。"
        try:
            self.start()
            data = self.request("/v1/chat/completions", {
                "model": ALIAS, "messages": [{"role": r, "content": s} for r,s in turns],
                "temperature": 0.7, "max_tokens": 240 if detailed else 100,
                "chat_template_kwargs": {"enable_thinking": False},
            }, timeout=65)
            return data["choices"][0]["message"]["content"] or ""
        except (OSError, ValueError, KeyError, IndexError, http.client.HTTPException):
            self.stop()
            return "本地 Qwen3.5-9B 暂时没有完成回答，请检查模型文件和可用内存后重试。"
        finally:
            self.lock.release()


server = LocalServer()
atexit.register(server.stop)
