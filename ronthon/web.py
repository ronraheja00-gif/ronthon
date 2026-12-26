"""The dashboard. Only reachable from this computer."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, flash, redirect, render_template, request, send_from_directory, url_for

from . import browser, config, db, reader, runner
from .llm import plan_use, signed_in

LABELS = {"found": "Found", "queued": "Queued", "submitting": "Sending", "submitted": "Submitted", "selected": "Selected",
          "not_selected": "Not selected", "skipped": "Skipped", "waiting": "Waiting", "needs_you": "Needs you",
          "ready": "Ready", "failed": "Failed"}
FILTERS = {"all": [s for s in LABELS if s not in ("found", "skipped")], "submitted": ["submitted", "submitting"],
           "selected": ["selected"], "in progress": ["queued", "waiting", "ready"], "needs you": ["needs_you"],
           "skipped": ["skipped", "failed"], "found": ["found"]}
SITES = {"devpost": "Devpost", "unstop": "Unstop", "devfolio": "Devfolio", "youtube": "YouTube"}
PER_PAGE = 10
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

app = Flask(__name__)
app.secret_key = os.urandom(24)


@app.before_request
def local_only():
    """Stops other websites from talking to this page through your browser."""
    if (urlsplit("//" + request.host).hostname or "") not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.method == "POST":
        origin = request.headers.get("Origin") or request.headers.get("Referer") or ""
        if urlsplit(origin).netloc != request.host:
            abort(403)


@app.template_filter("when")
def when(ts):
    if not ts:
        return "-"
    d = ts if isinstance(ts, datetime) else datetime.fromtimestamp(ts)
    return d.astimezone().strftime("%d %b %Y, %H:%M")


@app.context_processor
def shared():
    cfg = config.load()
    waiting = len(db.by_state("needs_you", "ready"))
    return {"cfg": cfg, "labels": LABELS, "agent": runner.status["now"], "needs": waiting, "missing": config.missing_setup(cfg)}


def heat(mode: str) -> dict:
    """Agent actions per cell: weekday by 2-hour block (last 7 days) or weekday by week (last 13 weeks)."""
    now = datetime.now()
    days, cols = (7, 12) if mode == "week" else (91, 13)
    grid = [[0] * cols for _ in range(7)]
    monday = (now - timedelta(days=now.weekday())).date()
    per_day = [0] * days
    with db.conn() as c:
        rows = c.execute("SELECT ts FROM events WHERE ts>?", (time.time() - days * 86400,)).fetchall()
    for r in rows:
        d = datetime.fromtimestamp(r["ts"])
        ago = (now.date() - d.date()).days
        if ago < days:
            per_day[ago] += 1
        col = d.hour // 2 if mode == "week" else 12 - (monday - (d.date() - timedelta(days=d.weekday()))).days // 7
        if 0 <= col < cols:
            grid[d.weekday()][col] += 1
    top = max(map(max, grid)) or 1
    return {"mode": mode, "min": min(per_day), "avg": round(sum(per_day) / days, 1), "max": max(per_day),
            "rows": [{"day": DAYS[i], "cells": [{"n": n, "level": 0 if not n else 1 + min(3, int(4 * n / (top + 1)))} for n in g]}
                     for i, g in enumerate(grid)],
            "cols": [f"{h * 2:02d}" for h in range(12)] if mode == "week" else [f"W{i - 12}" if i < 12 else "Now" for i in range(13)]}


def track(h: dict | None) -> dict | None:
    """The stages one entry has really been through, newest first."""
    if not h:
        return None
    steps = [e for e in db.events(h["id"], 200) if e["level"] != "warn"][:3]
    due = reader.deadline(h["brief"]) if h["brief"] else None
    return {**h, "steps": steps, "due": due}


@app.get("/")
def home():
    n = db.counts()
    week = time.time() - 7 * 86400
    with db.conn() as c:
        found_week = c.execute("SELECT COUNT(*) FROM hackathons WHERE created>?", (week,)).fetchone()[0]
    flt = request.args.get("show", "all")
    flt = flt if flt in FILTERS else "all"
    rows = sorted(db.by_state(*FILTERS[flt]), key=lambda h: -(h["updated"] or 0))
    page = max(1, request.args.get("page", 1, type=int))
    active = sorted(db.by_state("selected", "submitted", "submitting", "queued", "waiting", "ready", "needs_you"),
                    key=lambda h: -(h["updated"] or 0))
    entered = n.get("submitted", 0) + n.get("selected", 0) + n.get("not_selected", 0)
    stops = [("Found", sum(n.values())), ("Read", sum(v for k, v in n.items() if k != "found")),
             ("In progress", sum(n.get(k, 0) for k in ("queued", "ready", "waiting", "needs_you", "submitting"))),
             ("Submitted", entered), ("Selected", n.get("selected", 0))]
    upcoming = sorted(((d, h) for h in db.by_state("queued", "waiting", "ready", "needs_you")
                      if (d := reader.deadline(h["brief"] or {})) and d.timestamp() > time.time()), key=lambda x: x[0])
    for h in rows:
        h["due"] = reader.deadline(h["brief"]) if h["brief"] else None
    return render_template(
        "home.html", found=sum(n.values()), found_week=found_week, entered=entered, entered_week=db.submitted_since(week),
        selected=n.get("selected", 0), heat=heat("quarter" if request.args.get("heat") == "quarter" else "week"),
        track=track(active[0] if active else None), stops=stops, next_due=upcoming[0] if upcoming else None,
        filters=list(FILTERS), flt=flt, rows=rows[(page - 1) * PER_PAGE:page * PER_PAGE], total=len(rows), page=page, per=PER_PAGE,
        use=plan_use(), cap=config.load()["settings"]["max_plan_use"])


@app.get("/entry/<path:hid>")
def entry(hid):
    h = db.get(hid) or abort(404)
    folder = Path(h["workdir"]) if h["workdir"] else None
    files = [f for f in ("demo.mp4", "deck.pdf", "deck.pptx", "index.html") if folder and (folder / f).exists()]
    proof = sorted(p.name for p in (folder / "proof").glob("*.png")) if folder and (folder / "proof").exists() else []
    return render_template("entry.html", h=h, b=h["brief"], files=files, proof=proof, events=db.events(hid, 100),
                           due=reader.deadline(h["brief"]) if h["brief"] else None)


@app.get("/file/<path:hid>/-/<path:name>")
def file(hid, name):
    h = db.get(hid) or abort(404)
    if not h["workdir"]:
        abort(404)
    r = send_from_directory(h["workdir"], name)
    if name.endswith(".html"):  # generated code must not be able to touch the dashboard
        r.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-forms allow-modals"
    return r


@app.post("/entry/<path:hid>/do")
def entry_do(hid):
    h = db.get(hid) or abort(404)
    what = request.form.get("what")
    if what == "retry":
        db.update(hid, state="queued" if h["workdir"] or (h["brief"] and h["state"] == "skipped") else "found",
                  score=max(h["score"], config.load()["settings"]["min_score"]), attempts=0, next_check=0, reason="Trying again")
    elif what == "sent":
        db.update(hid, state="submitted", submitted_at=time.time(), reason="You confirmed it was sent")
    elif what == "approve":
        db.kv_set(f"approved:{hid}", "1")
        db.update(hid, state="queued", next_check=0, reason="Approved by you")
    elif what == "skip":
        db.update(hid, state="skipped", reason="Skipped by you")
    else:
        abort(400)
    runner.wake.set()
    return redirect(url_for("entry", hid=hid))


@app.get("/needs-you")
def needs_you():
    return render_template("needs.html", rows=db.by_state("needs_you", "ready"), questions=db.questions(answered=False))


@app.post("/answer")
def answer():
    text = request.form.get("answer", "").strip()
    if text:
        hid = db.answer(request.form.get("id", type=int), text)
        h = db.get(hid) if hid else None
        if h and h["state"] == "needs_you" and not [q for q in db.questions(answered=False) if q["hid"] == hid]:
            # Read again when the question was about eligibility; carry on with the form when work had already started.
            db.update(hid, state="queued" if h["workdir"] else "found", next_check=0, attempts=0, reason="Answered by you")
        runner.wake.set()
        flash("Saved. The agent will reuse this answer whenever it is asked again.")
    return redirect(url_for("needs_you"))


@app.route("/setup", methods=["GET", "POST"])
def setup():
    cfg = config.load()
    if request.method == "POST":
        f = request.form
        for section in ("profile", "secrets", "settings"):
            for k, old in cfg[section].items():
                name = f"{section}.{k}"
                if section == "settings" and k in ("paused", "voice", "sources"):
                    continue
                if isinstance(old, bool):
                    cfg[section][k] = name in f
                elif name in f:
                    v = f[name].strip()
                    if section == "secrets" and k != "gmail_address" and not v:
                        continue  # an empty box keeps the saved key
                    try:
                        cfg[section][k] = type(old)(v) if isinstance(old, (int, float)) else v
                    except ValueError:
                        flash(f"{k.replace('_', ' ').capitalize()} must be a number.")
        config.save(cfg)
        runner.wake.set()
        flash("Saved.")
        return redirect(url_for("setup"))
    return render_template("setup.html", claude=signed_in(), sites=SITES, opened={s: float(db.kv_get(f"login:{s}", "0")) for s in SITES},
                           has={k: bool(v) for k, v in cfg["secrets"].items()})


@app.post("/login/<site>")
def login(site):
    if site not in SITES:
        abort(404)
    try:
        browser.open_login(site)
        db.kv_set(f"login:{site}", time.time())
        flash(f"A Chrome window opened. Sign in to {SITES[site]}, then close that window.")
    except (RuntimeError, OSError) as e:
        flash(str(e))
    return redirect(url_for("setup"))


@app.post("/pause")
def pause():
    cfg = config.load()
    cfg["settings"]["paused"] = not cfg["settings"]["paused"]
    config.save(cfg)
    runner.wake.set()
    return redirect(url_for("home"))


@app.post("/run-now")
def run_now():
    db.kv_set("last_discover", 0)
    db.kv_set("last_inbox", 0)
    runner.wake.set()
    flash("Searching for new hackathons now.")
    return redirect(url_for("home"))
