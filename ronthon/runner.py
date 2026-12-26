"""The background worker: find, read, build, publish, submit, watch the inbox. One thing at a time, forever."""
from __future__ import annotations

import json
import shutil
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import browser, builder, config, db, discover, inbox, publish, reader, submit
from .llm import LLM, ClaudeDown, NotSignedIn, PlanLimit

READ_PER_ROUND = 8
wake = threading.Event()
status = {"now": "Starting"}


def say(text: str) -> None:
    status["now"] = text


def get_facts(cfg: dict) -> str:
    return config.facts(cfg, db.questions(answered=True))


def due(key: str, seconds: float) -> bool:
    return time.time() - float(db.kv_get(key, "0")) >= seconds


def find(cfg: dict, llm: LLM) -> None:
    say("Looking for hackathons")
    llm.check_room()
    today = datetime.now(timezone.utc).date().isoformat()
    discover.run(cfg, llm, today)
    db.kv_set("last_discover", time.time())
    fresh = [h for h in db.by_state("found") if not h["score"]]
    for i in range(0, len(fresh), 60):
        batch = fresh[i:i + 60]
        for hid, score in reader.triage(llm, batch, get_facts(cfg), today).items():
            db.update(hid, score=max(1, score))


def read_some(cfg: dict, llm: LLM) -> None:
    todo = [h for h in db.by_state("found") if h["score"] >= cfg["settings"]["min_score"]][:READ_PER_ROUND]
    if not todo:
        return
    with browser.signed_in(cfg["settings"]["show_browser"]) as ctx:
        for h in todo:
            say(f"Reading {h['title']}")
            llm.check_room()
            try:
                reader.process(llm, ctx, h, cfg, get_facts(cfg))
            except (PlanLimit, ClaudeDown, NotSignedIn):
                raise
            except Exception as e:
                fail(h, e)


def fail(h: dict, e: Exception) -> None:
    n = h["attempts"] + 1
    # A crash after the sending click must never lead to a second entry, so that case goes to the user.
    state = "needs_you" if db.get(h["id"])["state"] == "submitting" else "failed" if n >= 3 else h["state"]
    if state == "needs_you":
        e = RuntimeError(f"The send button was clicked but the result is unclear. Check the site. ({e})")
    db.update(h["id"], attempts=n, state=state, reason=str(e)[:500], next_check=time.time() + 3600 * n)
    db.log(f"Problem: {str(e)[:400]}", h["id"], "warn")
    config.path("errors.log").open("a", encoding="utf-8").write(f"\n{datetime.now()} {h['id']}\n{traceback.format_exc()}")


def enter_one(cfg: dict, llm: LLM, h: dict) -> None:
    """Resumable: each finished stage is saved, so a restart continues where it stopped."""
    hid, brief = h["id"], h["brief"]
    due_at = reader.deadline(brief)
    if due_at and due_at < datetime.now(timezone.utc):
        db.update(hid, state="skipped", reason="The deadline passed before it could be sent")
        return
    folder = config.path("work", "".join(c if c.isalnum() else "-" for c in hid))
    folder.mkdir(parents=True, exist_ok=True)
    db.update(hid, workdir=str(folder))
    show, links, pack = cfg["settings"]["show_browser"], h["links"] or {}, None
    if not brief["accepts_entries_now"]:
        pass  # registration only; the work is built when its round opens
    elif brief["needs_prototype"] or brief["needs_deck"] or brief["needs_video"] or brief["needs_repo"]:
        if (folder / "pack.json").exists():
            pack = json.loads((folder / "pack.json").read_text("utf-8"))
        else:
            say(f"Building for {h['title']}")
            pack = build(llm, h, cfg, folder)
        if "repo" not in links:
            say(f"Publishing {pack['name']} on GitHub")
            links |= publish.github(cfg["secrets"]["github_token"], folder, pack, cfg["profile"]["full_name"])
            db.update(hid, links=links)
            db.log(f"Live at {links['live']}", hid)
    with browser.signed_in(show) as ctx:
        if pack and brief["needs_video"] and "video" not in links and cfg["settings"]["use_youtube"]:
            say(f"Uploading the video for {pack['name']}")
            o = submit.upload_video(llm, ctx, {**h, "links": links}, get_facts(cfg), pack, folder)
            if o.status != "uploaded" or not o.link:
                submit.apply({**h, "links": links}, o if o.status != "uploaded" else submit.Outcome(status="not_possible", reason="No video link"))
                return
            links["video"] = o.link
            db.update(hid, links=links, filled=[])
        say(f"Submitting to {h['title']}")
        o = submit.enter(llm, ctx, {**h, "links": links}, get_facts(cfg), pack, links, folder,
                         cfg["settings"]["auto_submit"] or db.kv_get(f"approved:{hid}") == "1")
        submit.apply({**h, "links": links}, o)


def build(llm: LLM, h: dict, cfg: dict, folder: Path) -> dict:
    """Builds the entry. If a plan limit cuts it off, the answers so far are kept and used when it resumes."""
    answers = folder / "answers"
    llm.keep_answers(answers)
    try:
        pack = builder.build(llm, h, cfg, get_facts(cfg), folder)
    except (PlanLimit, ClaudeDown, NotSignedIn):
        raise
    except Exception:
        shutil.rmtree(answers, ignore_errors=True)  # a failed attempt should be thought through again
        raise
    finally:
        llm.keep_answers(None)
    shutil.rmtree(answers, ignore_errors=True)
    return pack


def next_entry(cfg: dict) -> dict | None:
    if db.submitted_since(time.time() - 7 * 86400) >= cfg["settings"]["max_submissions_per_week"]:
        return None
    ready = [h for h in db.by_state("queued") if h["next_check"] <= time.time()]
    far = datetime.max.replace(tzinfo=timezone.utc)
    # Best fit first; among similar scores, the nearest deadline.
    return min(ready, key=lambda h: (-(h["score"] // 10), reader.deadline(h["brief"]) or far), default=None)


def tick(cfg: dict, llm: LLM) -> None:
    s = cfg["settings"]
    if due("last_inbox", s["inbox_every_minutes"] * 60):
        say("Checking email for results")
        db.kv_set("last_inbox", time.time())
        inbox.check(llm, cfg)
    for h in db.by_state("waiting"):
        if h["next_check"] and h["next_check"] <= time.time():
            db.update(h["id"], state="found", score=max(h["score"], s["min_score"]), next_check=0)
    if due("last_discover", s["discover_every_hours"] * 3600):
        find(cfg, llm)
    read_some(cfg, llm)
    h = next_entry(cfg)
    if h:
        llm.check_room()
        try:
            enter_one(cfg, llm, h)
        except (PlanLimit, ClaudeDown, NotSignedIn) as e:
            if db.get(h["id"])["state"] == "submitting":
                fail(h, e)  # cut off right after the sending click: never send it a second time
            raise
        except Exception as e:
            fail(h, e)


def tell_once(cfg: dict, key: str, text: str) -> None:
    """The single exception to 'only mail me when selected': the agent has stopped completely and cannot fix it itself."""
    if db.kv_get("alert") == key:
        return
    db.kv_set("alert", key)
    db.log(text, level="warn")
    try:
        inbox.notify(cfg, "Your hackathon agent has stopped", text)
    except OSError:
        pass


def forever() -> None:
    db.init()
    for h in db.by_state("submitting"):
        fail(h, RuntimeError("the app was closed while sending"))
    while True:
        cfg = config.load()
        pause = 60
        if config.missing_setup(cfg):
            say("Waiting for setup")
        elif cfg["settings"]["paused"]:
            say("Paused")
        else:
            try:
                tick(cfg, LLM(cfg))
                db.kv_set("alert", "")
                say("Idle. Watching for new hackathons and results")
            except PlanLimit as e:
                say(f"{e}. Continues automatically")
                pause = 900
            except NotSignedIn as e:
                say(str(e))
                tell_once(cfg, "claude", f"{e}. Close the agent and run its start file again: it opens the Claude sign-in.")
                pause = 900
            except ClaudeDown as e:
                say("Claude cannot be reached. Trying again soon")
                db.log(f"Claude: {str(e)[:300]}", level="warn")
                pause = 600
            except Exception as e:  # the worker must outlive any single failure
                say("Something went wrong. Trying again soon")
                db.log(f"{type(e).__name__}: {str(e)[:400]}", level="warn")
                config.path("errors.log").open("a", encoding="utf-8").write(f"\n{datetime.now()}\n{traceback.format_exc()}")
                pause = 300
        wake.wait(pause)
        wake.clear()
