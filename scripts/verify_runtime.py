"""Check local API, MCP and Streamlit startup without placing an order."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(url: str, process: subprocess.Popen, *, mcp: bool = False) -> None:
    deadline = time.monotonic() + 30
    with httpx.Client(timeout=2) as http:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"Service exited before becoming ready at {url}")
            try:
                if mcp:
                    response = http.post(url, headers={"Accept": "application/json, text/event-stream"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                            "protocolVersion": "2025-03-26", "capabilities": {},
                            "clientInfo": {"name": "runtime-check", "version": "1"}}})
                else:
                    response = http.get(url)
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
    raise RuntimeError(f"Service did not become ready at {url}")


def main() -> int:
    api, mcp, ui = free_port(), free_port(), free_port()
    env = os.environ.copy()
    env["TWIGGY_API_BASE"] = f"http://127.0.0.1:{api}"
    env["TWIGGY_MCP_URL"] = f"http://127.0.0.1:{mcp}/mcp"
    commands = [
        (["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api)],
         f"http://127.0.0.1:{api}/health", False),
        (["-m", "uvicorn", "mcp_server.server:app", "--host", "127.0.0.1", "--port", str(mcp)],
         f"http://127.0.0.1:{mcp}/mcp", True),
        (["-m", "streamlit", "run", "frontend/app.py", "--server.headless", "true",
          "--server.address", "127.0.0.1", "--server.port", str(ui), "--browser.gatherUsageStats", "false"],
         f"http://127.0.0.1:{ui}/_stcore/health", False),
    ]
    processes = []
    try:
        for args, url, is_mcp in commands:
            process = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.append(process)
            wait_for(url, process, mcp=is_mcp)
            print(f"Ready: {args[1]} {args[2]}")
    finally:
        for process in reversed(processes):
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
