"""Settings and the user's profile. Everything lives in one private folder on this computer."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

HOME = Path(os.environ.get("RONTHON_HOME", Path.home() / ".ronthon"))

DEFAULTS = {
    "profile": {
        "full_name": "", "email": "", "phone": "", "city": "", "state": "", "country": "India",
        "age_18_plus": False, "occupation": "", "organisation": "", "is_student": False,
        "course_and_year": "", "skills": "", "bio": "", "github_url": "", "linkedin_url": "",
        "website_url": "", "team_name": "", "team_members": "", "interests": "",
    },
    "secrets": {"github_token": "", "gmail_address": "", "gmail_app_password": ""},
    "settings": {
        "model": "opus",             # or "sonnet": uses less of the plan
        "authorised": False,          # user agreed that the agent may accept rules and submit for them
        "auto_submit": True,          # False = stop at the last button and wait
        "paused": False,
        "max_submissions_per_week": 3,
        "max_plan_use": 70,           # percent of the Claude plan after which nothing new is started
        "min_score": 60,
        "min_hours_left": 12,
        "discover_every_hours": 12,
        "inbox_every_minutes": 30,
        "sources": ["unstop", "devfolio", "websearch"],
        "use_devpost": True,          # the owner chose this knowing that Devpost's terms forbid automated access
        "use_youtube": True,          # the owner chose this knowing that YouTube restricts automated access
        "voice": "en_US-lessac-high",
        "show_browser": True,
    },
}

_lock = threading.Lock()


def path(*parts: str) -> Path:
    return HOME.joinpath(*parts)


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    f = path("config.json")
    if f.exists():
        saved = json.loads(f.read_text("utf-8"))
        for section, values in cfg.items():
            values.update({k: v for k, v in saved.get(section, {}).items() if k in values})
    return cfg


def save(cfg: dict) -> None:
    with _lock:
        HOME.mkdir(parents=True, exist_ok=True)
        tmp = path("config.json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path("config.json"))


def missing_setup(cfg: dict) -> list[str]:
    """Plain-language list of what still stops the agent from working on its own."""
    p, s, out = cfg["profile"], cfg["secrets"], []
    for key, label in [("full_name", "your full name"), ("email", "your email"), ("phone", "your phone number"),
                       ("city", "your city"), ("country", "your country"), ("occupation", "what you do"),
                       ("skills", "your skills")]:
        if not str(p[key]).strip():
            out.append(label)
    from .llm import signed_in  # imported late: llm needs this module
    if not signed_in():
        out.append("signing in to Claude")
    if not s["github_token"]:
        out.append("a GitHub token")
    if not (s["gmail_address"] and s["gmail_app_password"]):
        out.append("Gmail address and app password")
    if not cfg["settings"]["authorised"]:
        out.append("your permission to submit on your behalf")
    return out


def facts(cfg: dict, answers: list[dict]) -> str:
    """The only personal facts the agent may state. Never includes secrets."""
    rows = [f"{k.replace('_', ' ')}: {v}" for k, v in cfg["profile"].items() if v not in ("", None)]
    mates = [m for m in cfg["profile"]["team_members"].splitlines() if m.strip()]
    rows.append(f"team size: {1 + len(mates)}{'' if mates else ' (entering alone)'}")
    rows += [f"Q: {a['question']}\nA: {a['answer']}" for a in answers]
    return "\n".join(rows)
