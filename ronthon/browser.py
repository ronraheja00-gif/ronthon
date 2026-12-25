"""The agent's own Chrome.

You sign in once by hand in a normal Chrome window that uses a separate profile folder. The agent later opens the
same folder, so it is already signed in. It never sees or types your passwords.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

from . import config

LOCK = threading.Lock()  # one user of the profile folder at a time

LOGIN_SITES = {
    "devpost": "https://devpost.com/users/login",
    "unstop": "https://unstop.com/auth/login",
    "devfolio": "https://devfolio.co/signin",
    "youtube": "https://studio.youtube.com/",
}

# The agent has no business here, whatever a page tells it.
BLOCKED_HOSTS = ("mail.google.com", "myaccount.google.com", "passwords.google.com", "drive.google.com", "pay.google.com",
                 "checkout.stripe.com", "paypal.com", "razorpay.com", "payments.google.com")


def is_blocked(url: str) -> bool:
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https"):
        return url != "about:blank"
    if os.environ.get("RONTHON_TEST") != "1" and (
            host in ("localhost", "") or host.replace(".", "").isdigit() or ":" in host or host.endswith((".local", ".internal"))):
        return True
    s = config.load()["settings"]
    off = [h for h, on in (("devpost.com", s["use_devpost"]), ("youtube.com", s["use_youtube"])) if not on]
    return any(host == b or host.endswith("." + b) for b in (*BLOCKED_HOSTS, *off))


def chrome_path() -> str | None:
    """A real Chrome or Edge if there is one; otherwise Playwright's bundled Chromium is used."""
    override = os.environ.get("RONTHON_CHROME")
    if override:
        return override
    if sys.platform == "win32":
        roots = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        options = [Path(r) / tail for tail in (r"Google\Chrome\Application\chrome.exe",
                                              r"Microsoft\Edge\Application\msedge.exe") for r in roots if r]
    elif sys.platform == "darwin":
        options = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    else:
        options = [Path(p) for p in map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium")) if p]
    return next((str(p) for p in options if p.exists()), None)


def profile_dir() -> Path:
    d = config.path("chrome")
    d.mkdir(parents=True, exist_ok=True)
    return d


def open_login(site: str) -> None:
    """Opens an ordinary Chrome window (no automation attached) for you to sign in. Returns when you close it."""
    exe = chrome_path()
    if not exe:
        raise RuntimeError("Install Google Chrome first, then try again.")
    if not LOCK.acquire(blocking=False):
        raise RuntimeError("The agent is using its browser right now. Try again in a few minutes.")
    try:
        proc = subprocess.Popen([exe, f"--user-data-dir={profile_dir()}", "--no-first-run", "--no-default-browser-check",
                                 LOGIN_SITES[site]])
    except OSError:
        LOCK.release()
        raise

    def wait():
        proc.wait()
        LOCK.release()

    threading.Thread(target=wait, daemon=True).start()


@contextmanager
def signed_in(show: bool):
    """The signed-in browser, for reading event pages and filling forms."""
    with LOCK, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(profile_dir()), executable_path=chrome_path(), headless=not show, viewport={"width": 1280, "height": 900},
            # Same password store as the window you signed in with; otherwise your sessions cannot be read back.
            ignore_default_args=["--use-mock-keychain", "--password-store=basic"])
        ctx.set_default_timeout(20000)
        ctx.route("**/*", lambda r: r.abort() if r.request.is_navigation_request() and is_blocked(r.request.url)
                  else r.continue_())
        try:
            yield ctx
        finally:
            ctx.close()


@contextmanager
def sandbox(scale: float = 1.0):
    """A blank, offline browser for running generated prototypes. No logins, no network."""
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome_path(), headless=True)
        ctx = b.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=scale, offline=True)
        ctx.set_default_timeout(5000)
        ctx.scale = scale
        try:
            yield ctx
        finally:
            b.close()


@contextmanager
def clean_page(ctx):
    """A page with empty storage, so nothing saved by an earlier run of a prototype shows up in this one."""
    fresh = ctx.browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=ctx.scale, offline=True)
    fresh.set_default_timeout(5000)
    try:
        yield fresh.new_page()
    finally:
        fresh.close()


def goto(page, url: str) -> None:
    if is_blocked(url):
        raise PWError(f"Address not allowed: {url}")
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    settle(page)


def settle(page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=5000)
    except PWError:
        pass
    page.wait_for_timeout(400)


def page_text(page) -> str:
    parts = []
    for f in page.frames:
        try:
            parts.append(f.evaluate("() => document.body ? document.body.innerText : ''"))
        except PWError:
            continue
    return "\n".join(p for p in parts if p.strip())
