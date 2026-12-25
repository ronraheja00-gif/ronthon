"""python -m ronthon             start the agent and open the dashboard
python -m ronthon autostart    start it by itself whenever this computer is switched on"""
from __future__ import annotations

import logging
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from . import db, runner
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


def main() -> None:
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
