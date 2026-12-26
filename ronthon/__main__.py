"""python -m ronthon             start the agent and open the dashboard
python -m ronthon signin       connect your Claude plan (installs Claude Code if it is missing)
python -m ronthon autostart    start it by itself whenever this computer is switched on"""
from __future__ import annotations

import logging
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from . import db, llm, runner
from .web import app

PORT = 7717
ROOT = Path(__file__).resolve().parent.parent


def autostart() -> None:
    py = sys.executable
    if sys.platform == "win32":
        f = Path.home() / r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\ronthon.bat"
        text = f'@echo off\r\ncd /d "{ROOT}"\r\nstart "" /min "{py}" -m ronthon --quiet\r\n'
    elif sys.platform == "darwin":
        f = Path.home() / "Library/LaunchAgents/local.ronthon.plist"
        text = ('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>Label</key><string>local.ronthon</string>'
                f"<key>ProgramArguments</key><array><string>{py}</string><string>-m</string><string>ronthon</string>"
                f"<string>--quiet</string></array><key>WorkingDirectory</key><string>{ROOT}</string>"
                "<key>RunAtLoad</key><true/></dict></plist>")
    else:
        f = Path.home() / ".config/autostart/ronthon.desktop"
        text = f'[Desktop Entry]\nType=Application\nName=Ronthon\nPath={ROOT}\nExec="{py}" -m ronthon --quiet\n'
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, "utf-8")
    print(f"Done. Ronthon now starts with this computer. To undo, delete {f}")


def signin() -> None:
    """Runs in the start window, because the sign-in may ask for a code."""
    db.init()
    if llm.signed_in(fresh=True):
        return
    if not llm.find_claude():
        print("Installing Claude Code from claude.ai ...")
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://claude.ai/install.ps1 | iex"]
                       if sys.platform == "win32" else ["bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"])
    exe = llm.find_claude()
    if not exe:
        sys.exit("Claude Code could not be installed. Follow https://code.claude.com/docs/en/setup and then start again.")
    print("Sign in with your Claude account in the browser window that opens.")
    if subprocess.run([exe, "auth", "login", "--claudeai"]).returncode == 0:
        db.kv_set("claude_refused", "")
    if not llm.signed_in(fresh=True):
        sys.exit("Not signed in to Claude. Start again to retry.")
    print("Claude is connected.")


def main() -> None:
    if "signin" in sys.argv:
        return signin()
    if "autostart" in sys.argv:
        return autostart()
    url = f"http://127.0.0.1:{PORT}/"
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print(f"Already running: {url}")
            webbrowser.open(url)
            return
    db.init()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    threading.Thread(target=runner.forever, daemon=True).start()
    print(f"Ronthon is running. Dashboard: {url}\nKeep this window open. Press Ctrl+C to stop.")
    if "--quiet" not in sys.argv:
        threading.Timer(1, webbrowser.open, [url]).start()
    app.run("127.0.0.1", PORT, threaded=True)


if __name__ == "__main__":
    main()
