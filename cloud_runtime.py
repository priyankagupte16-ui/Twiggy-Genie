"""Manage loopback-only services for the Streamlit Cloud demonstration."""
from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_lock = threading.Lock()
_processes: list[subprocess.Popen] = []
_temporary: tempfile.TemporaryDirectory | None = None
_chat_turns: deque[float] = deque()
_chat_lock = threading.Lock()


def _available_ports() -> tuple[int, int]:
    with socket.socket() as first, socket.socket() as second:
        first.bind(("127.0.0.1", 0))
        second.bind(("127.0.0.1", 0))
        return first.getsockname()[1], second.getsockname()[1]


def _stop() -> None:
    global _temporary
    for process in reversed(_processes):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    _processes.clear()
    if _temporary is not None:
        _temporary.cleanup()
        _temporary = None


atexit.register(_stop)


def _wait_ready(url: str, process: subprocess.Popen, *, mcp: bool = False) -> None:
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        request = urllib.request.Request(url)
        if mcp:
            payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                  "clientInfo": {"name": "cloud-health", "version": "1"}}}
            request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.3)
    raise RuntimeError("A local demo service failed to start.")


def ensure_services() -> None:
    """Start services once per Streamlit process, using a disposable database."""
    global _temporary
    with _lock:
        if len(_processes) == 2 and all(p.poll() is None for p in _processes):
            return
        _stop()
        try:
            _temporary = tempfile.TemporaryDirectory(prefix="twiggy-cloud-")
            database = Path(_temporary.name) / "demo.db"
            shutil.copyfile(ROOT / "data" / "twiggy.db", database)
            api_port, mcp_port = _available_ports()
            api_url = f"http://127.0.0.1:{api_port}"
            mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"
            os.environ.update(TWIGGY_API_BASE=api_url, TWIGGY_MCP_URL=mcp_url, TWIGGY_CLOUD_DEMO="1")
            env = {k: v for k, v in os.environ.items() if not k.startswith(("GROQ_", "TWIGGY_ACCESS_TOKEN"))}
            env["TWIGGY_DATABASE_PATH"] = str(database)
            for module, port, url, is_mcp in (
                ("app.main:app", api_port, api_url + "/health", False),
                ("mcp_server.server:app", mcp_port, mcp_url, True),
            ):
                process = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", module, "--host", "127.0.0.1", "--port", str(port)],
                    cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                _processes.append(process)
                _wait_ready(url, process, mcp=is_mcp)
        except Exception:
            _stop()
            raise RuntimeError("Could not start the local demo services.") from None


def allow_cloud_chat() -> bool:
    """Limit shared provider usage across viewers of this process."""
    now = time.monotonic()
    with _chat_lock:
        while _chat_turns and now - _chat_turns[0] >= 86400:
            _chat_turns.popleft()
        if len(_chat_turns) >= 30 or sum(now - t < 60 for t in _chat_turns) >= 6:
            return False
        _chat_turns.append(now)
        return True
