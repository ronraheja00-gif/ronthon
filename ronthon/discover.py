"""Finds open hackathons. Each source returns plain listings; one source failing never stops the others."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

from . import db
from .llm import LLM

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; hackathon-finder)", "Accept": "application/json"}


def _strip(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).strip()


def _item(source: str, sid, title: str, url: str, **extra) -> dict:
    return {"id": f"{source}:{sid}", "source": source, "title": _strip(title), "url": url, **extra}


def devpost(http: httpx.Client, pages: int = 4) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        r = http.get("https://devpost.com/api/hackathons",
                     params={"challenge_type[]": "online", "status[]": "open", "page": page})
        r.raise_for_status()
        rows = r.json().get("hackathons", [])
        for h in rows:
            if h.get("invite_only"):
                continue
            out.append(_item("devpost", h["id"], h["title"], h["url"],
                             dates=h.get("submission_period_dates", ""), left=h.get("time_left_to_submission", ""),
                             prize=_strip(h.get("prize_amount", "")), entrants=h.get("registrations_count"),
                             themes=[t["name"] for t in h.get("themes", [])], organiser=h.get("organization_name", "")))
        if not rows:
            break
    return out


def unstop(http: httpx.Client, pages: int = 3) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        r = http.get("https://unstop.com/api/public/opportunity/search-result",
                     params={"opportunity": "hackathons", "oppstatus": "open", "per_page": 30, "page": page})
        r.raise_for_status()
        rows = (r.json().get("data") or {}).get("data") or []
        for h in rows:
            if h.get("isPaid") or h.get("region") == "offline":
                continue
            reg = h.get("regnRequirements") or {}
            url = h.get("seo_url") or "https://unstop.com/" + str(h.get("public_url", "")).lstrip("/")
            prizes = "; ".join(f"{p.get('rank')}: {p.get('cash')}" for p in h.get("prizes") or [] if p.get("cash"))
            out.append(_item("unstop", h["id"], h["title"], url, dates=f"registration ends {reg.get('end_regn_dt', '')}",
                             left=reg.get("remain_days", ""), prize=prizes, entrants=h.get("registerCount"),
                             themes=[f.get("name") for f in h.get("filters") or [] if f.get("name")][:12],
                             organiser=(h.get("organisation") or {}).get("name", "")))
        if not rows:
            break
    return out


def devfolio(http: httpx.Client) -> list[dict]:
    r = http.post("https://api.devfolio.co/api/search/hackathons",
                  json={"type": "application_open", "from": 0, "size": 50})
    r.raise_for_status()
    out = []
    for hit in ((r.json().get("hits") or {}).get("hits")) or []:
        h = hit.get("_source") or {}
        if not h.get("slug") or h.get("is_online") is False:
            continue
        out.append(_item("devfolio", h["slug"], h.get("name", h["slug"]), f"https://{h['slug']}.devfolio.co/",
                         dates=f"{h.get('starts_at', '')} to {h.get('ends_at', '')}", prize="",
                         entrants=h.get("participants_count"),
                         themes=[(t.get("theme") or t).get("name", "") for t in h.get("themes") or []],
                         organiser=""))
    return out


class WebHit(BaseModel):
    title: str
    url: str
    dates: str
    prize: str
    organiser: str
    themes: list[str]


class WebHits(BaseModel):
    hackathons: list[WebHit]


def websearch(llm: LLM, interests: str, country: str, today: str) -> list[dict]:
    found = llm.ask(
        "discover", "You find real, currently open online hackathons. Only list events whose own page you saw in search "
        "results, with the event's official URL. Leave a field as an empty string when the page does not say.",
        f"Today is {today}. Find online hackathons, idea challenges and buildathons that accept entries now, are free to "
        f"enter, and are open to people in {country}. Interests: {interests or 'any'}. "
        "Skip events hosted on devpost.com, unstop.com or devfolio.co: those are already covered.",
        WebHits, tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 8}])
    out = []
    for h in found.hackathons:
        parts = urlsplit(h.url)
        if parts.scheme != "https" or not parts.hostname or parts.hostname.endswith(("devpost.com", "unstop.com", "devfolio.co")):
            continue
        sid = hashlib.sha1((parts.hostname + parts.path.rstrip("/")).encode()).hexdigest()[:12]
        out.append(_item("web", sid, h.title, h.url, dates=h.dates, prize=h.prize, themes=h.themes, organiser=h.organiser))
    return out


def run(cfg: dict, llm: LLM, today: str) -> int:
    p, new = cfg["profile"], 0
    with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as http:
        sources = {"devpost": lambda: devpost(http), "unstop": lambda: unstop(http), "devfolio": lambda: devfolio(http),
                   "websearch": lambda: websearch(llm, p["interests"], p["country"], today)}
        for name in [*cfg["settings"]["sources"], *(["devpost"] if cfg["settings"]["use_devpost"] else [])]:
            try:
                items = sources[name]()
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                db.log(f"Could not read {name}: {type(e).__name__}: {str(e)[:200]}", level="warn")
                continue
            fresh = sum(db.add_listing(i) for i in items)
            new += fresh
            db.log(f"{name}: {len(items)} open, {fresh} new")
    return new
